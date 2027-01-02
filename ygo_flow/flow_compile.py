# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Compile/validate a ygo-flow/1 document with 1-based source locations.

This is the single entry used by:
  * the agent's flow_compile / flow_dryrun file tools (path -> file -> compile),
  * the decision bridge when the answer submits a flow_file/flow_path,
  * the review stage when it reads/polishes sandbox flow files.

Errors are dicts: {code, message, reason, [line, column, snippet, step, path]}.
line is 1-based (JSON source line).  reason is a short human-readable cause.
"""
import hashlib
import json
import os
import copy

from . import flow as flow_engine
from . import flow_check
from . import flow_locate
from . import flow_text
from . import flow_work
from . import core_dryrun
from . import flow_macro
from . import flow_subflow


def flow_doc_sha256(doc):
    """Same canonical hash convention as the host flow-store validator."""
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode("utf-8")).hexdigest()


def _dsl_map_for(text, doc=None):
    """line_map when *text* is a ygo-flow-text/3.0 source; None for JSON.

    2027-01-01 spsummon: when *doc* is a macro-expanded document, the
    original source text's line_map no longer matches its paths; the expansion
    registers its remapped line_map keyed by (text sha, doc sha).
    """
    try:
        if isinstance(doc, dict):
            from . import flow_macro
            lm = flow_macro.cached_line_map(text, doc)
            if isinstance(lm, dict) and lm:
                return lm
    except Exception:
        pass
    if not (isinstance(text, str) and flow_text.is_text_dsl(text)):
        return None
    try:
        return flow_text.parse_flow_text_with_map(text).line_map
    except Exception:
        return {}


def _annotate_errors(errors, text, doc=None, dsl_map=None):
    """Attach 1-based locations; text DSL uses its own line_map."""
    if dsl_map is None:
        return flow_locate.annotate_errors(errors, text, doc=doc)
    out = []
    for e in errors or []:
        if isinstance(e, dict) and e.get("line"):
            out.append(e)
            continue
        base = flow_locate.annotate_errors([e], None, doc=doc)
        out.extend(flow_text.attach_locations(base, text, dsl_map))
    return out



def _annotate_entry_errors(errors, text, orig_doc, resume_entry):
    """Annotate instantiated-suffix errors against the JSON/text template.

    Suffix paths are mapped back to the template step paths via path_map_rev
    before flow_locate resolves 1-based template line/snippet/step.
    """
    meta = resume_entry if isinstance(resume_entry, dict) else {}
    rev = meta.get("path_map_rev") if isinstance(meta.get("path_map_rev"), dict) else {}
    keys = sorted(rev.keys(), key=len, reverse=True)

    def remap(p):
        if not isinstance(p, str) or not p:
            return p
        for new in keys:
            old = rev.get(new)
            if not isinstance(old, str):
                continue
            if p == new:
                return old
            if p.startswith(new + ".") or p.startswith(new + "["):
                return old + p[len(new):]
        return p

    def rewrite(msg):
        s = str(msg or "")
        for new in keys:
            old = rev.get(new)
            if isinstance(old, str) and new in s:
                s = s.replace(new, old)
        return s

    out = []
    for e in errors or []:
        if isinstance(e, dict):
            d = dict(e)
            for k in ("path", "default_path"):
                if isinstance(d.get(k), str) and d.get(k):
                    d[k] = remap(d.get(k))
            if isinstance(d.get("message"), str):
                d["message"] = rewrite(d.get("message"))
            out.append(d)
        else:
            out.append(rewrite(e))
    return _annotate_errors(out, text, doc=orig_doc, dsl_map=None)


def _flow_id_from_path(path):
    """File-stem flow id for 3.0 bare text compiled from a sandbox path."""
    if not path:
        return None
    name = os.path.basename(str(path))
    low = name.lower()
    for ext in (".flow.txt", ".flow"):
        if low.endswith(ext):
            name = name[:len(name) - len(ext)]
            break
    return name


def _doc_from_source(text, flow_id=None, resume=None, entry=None, card_db=None):
    """Parse JSON or text DSL -> (doc, errors, format, line_map, annotation_lines,
    resume_entry, template_doc).  Entry semantics come from the single
    flow_text.prepare_doc_from_source implementation (RFC 3.4 matrix)."""
    fmt_guess = "text" if flow_text.is_text_dsl(text) else "json"
    try:
        prepared = flow_text.prepare_doc_from_source(
            text, flow_id=flow_id, resume=resume, entry=entry, card_db=card_db)
    except flow_text.FlowTextError as exc:
        return None, [exc.as_error()], fmt_guess, None, [], None, None
    return (prepared.get("doc"), [], prepared.get("format") or fmt_guess,
            prepared.get("line_map"), prepared.get("annotation_lines") or [],
            prepared.get("resume_entry"), prepared.get("template_doc"))


def _skeleton_key(entry):
    """Identity of one scope header: op + card selector only."""
    ident = {}
    if isinstance(entry, dict):
        for k in ("card", "card_id", "name_contains", "text_contains", "phase", "owner"):
            if k in entry and entry.get(k) not in (None, ""):
                ident[k] = entry.get(k)
        op = entry.get("op")
    else:
        op = None
    return (op, json.dumps(ident, ensure_ascii=False, sort_keys=True))


def _skeleton_display(entries, card_db=None):
    if not entries:
        return "（空）"
    parts = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        s = str(e.get("op") or "?")
        if e.get("op") == "phase":
            s = ("opp " if e.get("owner") == "opponent" else "") + "phase " + str(e.get("phase") or "?")
            parts.append(s)
            continue
        nm = e.get("card")
        cid = e.get("card_id")
        # 2027-01-02 name-aware display: resolve the card name from its id so a
        # skeleton reads "activate 闪刀起动-连刀(9726840)" not a bare "activate 9726840".
        if card_db is not None and nm in (None, "") and cid not in (None, ""):
            nm = _card_name_by_id(card_db, cid) or None
        if card_db is not None and nm not in (None, "") and cid not in (None, ""):
            s += " %s(%s)" % (nm, cid)
            parts.append(s)
            continue
        if nm is None:
            nm = cid
        if nm is None:
            names = e.get("name_contains")
            if isinstance(names, (list, tuple)):
                nm = "/".join(str(x) for x in names)
        if nm is not None:
            s += " " + str(nm)
        parts.append(s)
    return " → ".join(parts)


def _skeleton_has_identity(header):
    """A scope header identifies its card (op alone is not an identity)."""
    if not isinstance(header, dict):
        return False
    if header.get("op") == "phase":
        return bool(header.get("phase"))
    for k in ("card", "card_id", "name_contains", "text_contains", "names"):
        v = header.get(k)
        if v not in (None, "", [], ()):
            return True
    return False


def skeleton_identity_missing_errors(expect):
    """Diagnose an expected skeleton whose action headers lost card identity.

    2027-01-01 r13 P0: flow_lead_step_dedup used to append open_actions without
    step_card_identity, so the expected skeleton was a bare `activate` and the
    resume-skeleton rule asked the model to write a bare `activate` header.
    That is a state defect, not a flow the model can infer.  Report it clearly
    (and recommend the dynamic-entry / plain single-step exits) instead of
    demanding a bare op header.  The writer now always stores the identity; this
    is the defensive fast-fail for legacy state."""
    out = []
    if not isinstance(expect, dict):
        return out
    prev = expect.get("skeleton") if isinstance(expect.get("skeleton"), list) else []
    for i, h in enumerate(prev):
        if not isinstance(h, dict):
            continue
        if not _skeleton_has_identity(h):
            out.append({
                "code": "resume_skeleton_identity_missing",
                "message": (
                    "期望骨架第 %d 层只有裸 op %r（缺少卡指称）——这是旧状态缺陷，"
                    "不要往 flow 文件里写裸 %s；手写 resume 已停用。请改用提交层动态 entry"
                    "（flow_file 指同一模板 + resume:true + entry:'<定位器>'），或直接按普通单步"
                    "/新 flow 回答当前 prompt" % (i, h.get("op"), h.get("op"))),
                "reason": "expected skeleton header lost card identity (state defect)",
                "level": i,
                "expected": _skeleton_display([h]),
            })
    return out




def skeleton_compare(expected, got):
    """Compare two scope skeletons; return first differing level (old rule)."""
    prev = expected if isinstance(expected, list) else []
    cur = got if isinstance(got, list) else []
    if len(prev) == len(cur):
        for i, (a, b) in enumerate(zip(prev, cur)):
            if _skeleton_key(a) != _skeleton_key(b):
                return {"ok": False, "diff": i, "expected": prev, "got": cur}
        return {"ok": True, "diff": None, "expected": prev, "got": cur}
    diff = 0
    for i, (a, b) in enumerate(zip(prev, cur)):
        if _skeleton_key(a) != _skeleton_key(b):
            diff = i
            break
    else:
        diff = min(len(prev), len(cur))
    if diff >= len(cur):
        diff = max(0, len(cur) - 1)
    return {"ok": False, "diff": diff, "expected": prev, "got": cur}


def _entry_op_compat(a, b):
    """activate/chain are the same in-flight chain layer; other ops exact."""
    a = str(a or "")
    b = str(b or "")
    if a == b:
        return True
    return set((a, b)) == set(("activate", "chain"))


def _card_name_by_id(card_db, cid):
    if card_db is None or cid is None:
        return ""
    try:
        c = card_db.get(int(cid))
        return str((c or {}).get("name") or "")
    except Exception:
        return ""


def _card_id_by_name(card_db, name):
    if card_db is None or not name:
        return None
    try:
        c = card_db.by_name(str(name))
        return (c or {}).get("id")
    except Exception:
        return None


def _skeleton_live_match(entry, live, card_db=None):
    """Does a skeleton header match one live in-flight action record?"""
    if not isinstance(entry, dict) or not isinstance(live, dict):
        return False
    eop = str(entry.get("op") or "")
    lop = live.get("op")
    lop = str(lop) if lop not in (None, "") else None
    if lop is None:
        # params.card of the current prompt has no action op of its own.  It is
        # valid evidence for an action/card-effect resolution prompt only.
        if eop not in ("activate", "chain", "summon", "spsummon"):
            return False
    elif not _entry_op_compat(eop, lop):
        return False
    en = entry.get("card")
    if en is None:
        en = entry.get("name")
    eid = entry.get("card_id")
    enc = entry.get("name_contains")
    etc = entry.get("text_contains")
    ln = live.get("card")
    if ln is None:
        ln = live.get("name")
    lid = live.get("card_id")
    if lid is None:
        lid = live.get("id")
    has_identity = any(x not in (None, "", []) for x in (en, eid, enc, etc))
    if not has_identity:
        return True
    if en not in (None, ""):
        if ln not in (None, "") and str(ln) == str(en):
            return True
        if lid not in (None, "") and card_db is not None:
            if str(_card_id_by_name(card_db, en) or "") == str(lid):
                return True
    if eid not in (None, ""):
        if lid not in (None, "") and str(eid) == str(lid):
            return True
        if ln not in (None, "") and card_db is not None:
            if str(_card_name_by_id(card_db, eid) or "") == str(ln):
                return True
    if enc not in (None, ""):
        vals = list(enc) if isinstance(enc, (list, tuple)) else [enc]
        if ln not in (None, "") and any(str(x) in str(ln) for x in vals):
            return True
    if etc not in (None, ""):
        vals = list(etc) if isinstance(etc, (list, tuple)) else [etc]
        if ln not in (None, "") and any(str(x) in str(ln) for x in vals):
            return True
    return False


def _params_card_live(params):
    if not isinstance(params, dict):
        return None
    c = params.get("card")
    if isinstance(c, dict):
        nm = c.get("name") or c.get("card")
        cid = c.get("card_id") if c.get("card_id") is not None else c.get("id")
        if nm or cid is not None:
            return {"op": None, "card": nm, "card_id": cid,
                    "source": "params_card"}
    if isinstance(c, str) and c:
        return {"op": None, "card": c, "source": "params_card"}
    nm = params.get("card_name") or params.get("name")
    cid = params.get("card_id")
    if nm or cid is not None:
        return {"op": None, "card": nm, "card_id": cid,
                "source": "params_card"}
    return None


def _obs_chain_live(obs):
    """Ours (+unknown owner) chain layers as live stack records."""
    out = []
    if not isinstance(obs, dict):
        return out
    chain = obs.get("chain") if isinstance(obs.get("chain"), list) else []
    owners = obs.get("chain_owners") if isinstance(obs.get("chain_owners"), list) else []
    for i, entry in enumerate(chain):
        owner = owners[i] if i < len(owners) else None
        if isinstance(owner, str) and owner.lower() in ("opponent", "opp", "1"):
            continue
        nm = None
        cid = None
        if isinstance(entry, dict):
            nm = entry.get("name") or entry.get("card")
            cid = entry.get("card_id") if entry.get("card_id") is not None else entry.get("id")
        elif isinstance(entry, str):
            nm = entry
        if not nm and cid is None:
            continue
        out.append({"op": "chain", "card": nm, "card_id": cid,
                    "source": "obs_chain", "owner": owner})
    return out


def _compare_live_stack(actions, stack, card_db=None):
    """Compare skeleton action headers with a live chain stack (outer->inner).

    Returns {ok: True|False|None, level: skeleton action index or None}.
    False = a positive contradiction; None = outer levels could not be checked.
    """
    if not actions or not stack:
        return {"ok": None, "level": None}
    idx = None
    for i in range(len(stack) - 1, -1, -1):
        if _skeleton_live_match(actions[-1], stack[i], card_db):
            idx = i
            break
    if idx is not None:
        for j in range(1, len(actions)):
            si = idx - j
            if si < 0:
                return {"ok": None, "level": None}
            if not _skeleton_live_match(actions[-1 - j], stack[si], card_db):
                return {"ok": False, "level": len(actions) - 1 - j}
        return {"ok": True, "level": None}
    outer = actions[:-1]
    if not outer:
        return {"ok": None, "level": None}
    k = min(len(outer), len(stack))
    for j in range(k):
        if not _skeleton_live_match(outer[-1 - j], stack[-1 - j], card_db):
            return {"ok": False, "level": len(actions) - 2 - j}
    return {"ok": (True if k >= len(outer) else None), "level": None}


def _skeleton_action_headers(stack):
    """Action-only skeleton headers (2027-01-01 P0, r14).

    `phase` / `opp phase` entries are execution anchors shown next to the
    action skeleton, never in-flight actions themselves.  Every adapter stack
    (flow_resume_expect, tail_chain, open_actions, obs chain, receipts) must be
    compared action-only: a phase header in the expectation must not shift the
    positional comparison and reject a correct dynamic entry.  Phase surface
    validation still happens in entry_skeleton_check (against obs.phase and
    turn_player) and is intentionally NOT dropped here.
    """
    out = []
    for h in (stack if isinstance(stack, list) else []):
        if isinstance(h, dict) and str(h.get("op") or "") != "phase":
            out.append(h)
    return out


def _compare_header_stack(actions, stack, card_db=None):
    """Compare skeleton action headers with a stack of header dicts.

    Phase anchors in the stack are display-only: compare actions only.
    """
    prev = _skeleton_action_headers(stack)
    if not prev or not actions:
        return {"ok": None, "level": None}
    idx = None
    for i in range(len(prev) - 1, -1, -1):
        if _skeleton_live_match(actions[-1], prev[i], card_db):
            idx = i
            break
    if idx is not None:
        for j in range(1, len(actions)):
            si = idx - j
            if si < 0:
                return {"ok": None, "level": None}
            if not _skeleton_live_match(actions[-1 - j], prev[si], card_db):
                return {"ok": False, "level": len(actions) - 1 - j}
        return {"ok": True, "level": None}
    k = min(len(actions) - 1, len(prev))
    for j in range(k):
        if not _skeleton_live_match(actions[len(actions) - 2 - j], prev[len(prev) - 1 - j], card_db):
            return {"ok": False, "level": len(actions) - 2 - j}
    return {"ok": (True if k >= len(actions) - 1 else None), "level": None}


def _entry_skeleton_error(code, level, skeleton, deep, message, observed=None,
                          evidence=None, reason="", card_db=None):
    err = {"code": code, "message": message, "reason": reason or message,
           "level": int(level), "path": deep.get("path"),
           "expected": _skeleton_display([deep], card_db),
           "observed": observed if observed is not None else "",
           "evidence": list(evidence or []),
           "skeleton": skeleton,
           "skeleton_display": _skeleton_display(skeleton, card_db)}
    if deep.get("line"):
        err["line"] = int(deep.get("line"))
    if deep.get("column"):
        err["column"] = int(deep.get("column"))
    return err


def entry_skeleton_check(skeleton, ctx, card_db=None):
    """Dynamic-resume chain/action skeleton safety net (RFC 3.6).

    Only the current in-flight action (the innermost skeleton header) must be
    provable from live state: active flow open_actions, obs.chain, current
    prompt params.card, flow_resume_expect, and this duel's execution receipts.
    Earlier prefix steps are never inspected.  Empty skeleton = top-level entry
    (no check).  Returns {errors, verified, evidence, checked_levels,
    outer_unchecked, skeleton, skeleton_display}.
    """
    sk = [e for e in (skeleton or []) if isinstance(e, dict)]
    if not sk:
        return {"errors": [], "verified": None, "evidence": [],
                "checked_levels": 0, "outer_unchecked": False,
                "skeleton": [], "skeleton_display": _skeleton_display([])}
    ctx = ctx if isinstance(ctx, dict) else {}
    obs = ctx.get("obs") if isinstance(ctx.get("obs"), dict) else {}
    prompt = str(ctx.get("prompt") or "")
    actions = _skeleton_action_headers(sk)
    action_levels = [i for i, e in enumerate(sk) if str(e.get("op") or "") != "phase"]
    phase_missing = []
    evidence = []
    checked = 0
    display = _skeleton_display(sk, card_db)
    for i, e in enumerate(sk):
        if str(e.get("op") or "") != "phase":
            continue
        want = e.get("phase")
        owner = e.get("owner") or "you"
        raw_phase = obs.get("phase") if isinstance(obs, dict) else None
        tp = str(obs.get("turn_player") or "") if isinstance(obs, dict) else ""
        if not raw_phase or not tp:
            phase_missing.append((i, e))
            continue
        got = flow_engine.phase_anchor_of_obs(raw_phase)
        if got is None:
            phase_missing.append((i, e))
            continue
        want_tp = "opponent" if owner == "opponent" else "you"
        if got != want or tp != want_tp:
            # 2027-01-01 instant phase: when a phase header is followed by an
            # action header, the entry is inside that phase's action scope
            # (pre_steps chain or an in-phase sibling).  For pre_steps the
            # engine has not reached the declared phase yet (obs is the previous
            # phase, e.g. phase Main1 { chain ... } entered at Draw/Standby).
            # Treat a same-owner earlier logical phase as phase context; the
            # in-flight action itself is still proven below by live evidence.
            _allow_ctx = False
            try:
                _after = [e for e in sk[i + 1:]
                          if str(e.get("op") or "") not in ("", "phase")]
                _ranks = getattr(flow_engine, "_PHASE_RANK", {})
                if (_after and tp == want_tp and got in _ranks
                        and want in _ranks and _ranks[got] <= _ranks[want]):
                    _allow_ctx = True
            except Exception:
                _allow_ctx = False
            if _allow_ctx:
                if "phase_surface" not in evidence:
                    evidence.append("phase_surface")
                if "phase_pre_context" not in evidence:
                    evidence.append("phase_pre_context")
                checked += 1
                continue
            msg = ("entry_skeleton_mismatch[%d]: \u9aa8\u67b6 phase \u5934 %s \u4e0e\u5f53\u524d\u9636\u6bb5\u8868\u9762\u4e0d\u7b26\uff1a"
                   "obs.phase=%s\uff08\u903b\u8f91 %s\uff09turn_player=%s\uff1b\u5f53\u524d prompt=%s\u3002"
                   "\u8bf7\u628a entry \u6362\u5230\u5f53\u524d\u786e\u5b9e\u5728\u98de\u7684\u52a8\u4f5c/\u9636\u6bb5\u5185\u90e8\uff08\u6216\u5220\u6389 resume \u91cd\u65b0\u89c4\u5212\uff09"
                   % (i, _skeleton_display([e], card_db), raw_phase, got, tp, prompt))
            return {"errors": [_entry_skeleton_error("entry_skeleton_mismatch", i, sk, e,
                                                    msg, observed="phase mismatch",
                                                    evidence=evidence,
                                                    reason="phase surface mismatch", card_db=card_db)],
                    "verified": False, "evidence": evidence,
                    "checked_levels": checked, "outer_unchecked": False,
                    "skeleton": sk, "skeleton_display": display}
        if "phase_surface" not in evidence:
            evidence.append("phase_surface")
        checked += 1
    if not actions:
        deep_i = len(sk) - 1
        deep = sk[deep_i]
        if phase_missing:
            msg = ("entry_skeleton_unverified[%d]: entry \u5728 phase %s \u5185\uff0c\u4f46\u5f53\u524d observation \u7f3a phase/"
                   "turn_player\uff0c\u65e0\u6cd5\u786e\u8ba4\u5f53\u524d\u9636\u6bb5\u8868\u9762\uff1b\u5f53\u524d prompt=%s\u3002"
                   "\u8bf7\u6539 entry \u6307\u5411\u5f53\u524d prompt \u5bf9\u5e94\u7684\u6b65\u9aa4\uff0c\u6216\u53bb\u6389 resume \u76f4\u63a5\u63d0\u4ea4\u5b8c\u6574\u8ba1\u5212"
                   % (deep_i, deep.get("phase"), prompt))
            return {"errors": [_entry_skeleton_error("entry_skeleton_unverified", deep_i,
                                                    sk, deep, msg, observed="none",
                                                    evidence=[],
                                                    reason="phase surface unknown", card_db=card_db)],
                    "verified": False, "evidence": evidence,
                    "checked_levels": checked, "outer_unchecked": False,
                    "skeleton": sk, "skeleton_display": display}
        return {"errors": [], "verified": True, "evidence": evidence,
                "checked_levels": checked, "outer_unchecked": False,
                "skeleton": sk, "skeleton_display": display}
    deep = actions[-1]
    deep_i = action_levels[-1]
    af = ctx.get("active_flow") if isinstance(ctx.get("active_flow"), dict) else {}
    live = []
    open_live = []
    for oa in (af.get("open_actions") or []):
        if isinstance(oa, dict):
            item = dict(oa)
            item.setdefault("source", "active_flow_open_action")
            live.append(item)
            open_live.append(item)
    tail_live = []
    if af.get("resolution_cut") and isinstance(af.get("tail_chain"), list):
        for h in _skeleton_action_headers(af.get("tail_chain")):
            item = dict(h)
            item["source"] = "active_flow_resolution_cut"
            if not item.get("op"):
                item["op"] = "activate"
            live.append(item)
            tail_live.append(item)
    chain_live = _obs_chain_live(obs)
    for c in chain_live:
        live.append(c)
    pc = _params_card_live(ctx.get("params"))
    if pc:
        live.append(pc)
    receipt_live = []
    runs = ctx.get("runs") if isinstance(ctx.get("runs"), list) else []
    for _run in ([af] + runs):
        if not isinstance(_run, dict):
            continue
        _ex = _run.get("executed") if isinstance(_run.get("executed"), list) else []
        for row in _ex[-64:]:
            if not isinstance(row, dict):
                continue
            if str(row.get("op") or "") not in ("activate", "chain", "summon",
                                                 "spsummon", "set_monster",
                                                 "set_spell", "reposition"):
                continue
            item = dict(row)
            item["source"] = "receipts"
            if not item.get("op"):
                item["op"] = "activate"
            live.append(item)
            receipt_live.append(item)
    # 2027-01-02: receipts are HISTORICAL executed actions, not proof of being
    # in-flight.  Positive live evidence (open_actions / resolution_cut tail /
    # obs.chain / params.card) outranks receipts: a skeleton that matches only a
    # settled receipt while live evidence contradicts it is a mismatch (sky-03
    # latent false-pass: writing 交闪63166095 while 连刀9726840 is in flight).
    # Receipts remain a fallback ONLY when no positive live evidence exists
    # (post-completion continuation).
    primary_live = list(open_live) + list(tail_live) + list(chain_live) + ([pc] if pc else [])
    matched_primary = []
    for item in primary_live:
        if _skeleton_live_match(deep, item, card_db):
            src = str(item.get("source") or "live")
            if src not in matched_primary:
                matched_primary.append(src)
    matched_receipts = []
    for item in receipt_live:
        if _skeleton_live_match(deep, item, card_db):
            src = str(item.get("source") or "receipts")
            if src not in matched_receipts:
                matched_receipts.append(src)
    if matched_primary:
        for src in matched_primary:
            if src not in evidence:
                evidence.append(src)
        checked += 1
    elif primary_live:
        obs_bits = []
        for item in primary_live[:6]:
            obs_bits.append("%s:%s" % (item.get("source") or "live",
                                       _skeleton_display([item], card_db)))
        observed = "; ".join(obs_bits)
        hist = ""
        if matched_receipts:
            hist = (" 骨架仅匹配历史已结算回执（%s）；历史动作不能证明当前在飞。"
                    % ", ".join(matched_receipts))
        msg = ("entry_skeleton_mismatch[%d]: 骨架最内层 %s 与当前行动不符：当前在飞证据=%s；"
               "当前 prompt=%s。%s请把 entry 换到当前确实在飞的动作内部（或删掉 resume 重新规划）"
               % (deep_i, _skeleton_display([deep], card_db), observed, prompt, hist))
        return {"errors": [_entry_skeleton_error("entry_skeleton_mismatch", deep_i,
                                                sk, deep, msg, observed=observed,
                                                evidence=[],
                                                reason="live action contradicts innermost skeleton header",
                                                card_db=card_db)],
                "verified": False, "evidence": evidence,
                "checked_levels": checked, "outer_unchecked": False,
                "skeleton": sk, "skeleton_display": display}
    elif matched_receipts:
        for src in matched_receipts:
            if src not in evidence:
                evidence.append(src)
        checked += 1
    else:
        if live:
            obs_bits = []
            for item in live[:6]:
                obs_bits.append("%s:%s" % (item.get("source") or "live",
                                           _skeleton_display([item], card_db)))
            observed = "; ".join(obs_bits)
            msg = ("entry_skeleton_mismatch[%d]: 骨架最内层 %s 与当前行动不符：无正向在飞证据，仅历史回执=%s；"
                   "当前 prompt=%s。请把 entry 换到当前确实在飞的动作内部（或删掉 resume 重新规划）"
                   % (deep_i, _skeleton_display([deep], card_db), observed, prompt))
            return {"errors": [_entry_skeleton_error("entry_skeleton_mismatch", deep_i,
                                                    sk, deep, msg, observed=observed,
                                                    evidence=[],
                                                    reason="live action contradicts innermost skeleton header",
                                                    card_db=card_db)],
                    "verified": False, "evidence": evidence,
                    "checked_levels": checked, "outer_unchecked": False,
                    "skeleton": sk, "skeleton_display": display}
        observed = ("open_actions empty, obs.chain empty, current prompt params.card does not contain it"
                    " (obs.phase=%s turn_player=%s)" % (
                        obs.get("phase") if isinstance(obs, dict) else None,
                        obs.get("turn_player") if isinstance(obs, dict) else None))
        msg = ("entry_skeleton_unverified[%d]: entry 在 %s 的 follow 内（skeleton=%s），"
               "但当前没有任何证据表明该行动已发动/在结算中（%s）。"
               "若它不是当前在飞行动，请改 entry 指向当前 prompt 对应的步骤，或去掉 resume 直接提交完整计划"
               % (deep_i, _skeleton_display([deep], card_db), display, observed))
        return {"errors": [_entry_skeleton_error("entry_skeleton_unverified", deep_i,
                                                sk, deep, msg, observed="none",
                                                evidence=[],
                                                reason="no live evidence confirms innermost skeleton header",
                                                card_db=card_db)],
                "verified": False, "evidence": evidence,
                "checked_levels": checked, "outer_unchecked": False,
                "skeleton": sk, "skeleton_display": display}
    outer_unchecked = False
    adapters = []
    if chain_live:
        adapters.append(("obs_chain", _skeleton_action_headers(chain_live), "live"))
    if open_live:
        adapters.append(("active_flow_open_action", _skeleton_action_headers(open_live), "live"))
    if tail_live:
        adapters.append(("active_flow_resolution_cut", _skeleton_action_headers(tail_live), "header"))
    if receipt_live:
        adapters.append(("receipts", _skeleton_action_headers(receipt_live), "live"))
    fre = ctx.get("flow_resume_expect")
    if isinstance(fre, dict) and isinstance(fre.get("skeleton"), list) and fre.get("skeleton"):
        adapters.append(("flow_resume_expect",
                         _skeleton_action_headers(fre.get("skeleton")), "header"))
    for src, stack, kind in adapters:
        if kind == "live":
            cmp = _compare_live_stack(actions, stack, card_db)
        else:
            if src == "flow_resume_expect":
                prev = _skeleton_action_headers(stack)
                cmp = {"ok": None, "level": None}
                if prev:
                    k = min(len(prev), len(actions))
                    for j in range(k):
                        if not _skeleton_live_match(actions[j], prev[j], card_db):
                            cmp = {"ok": False, "level": j}
                            break
                    else:
                        if len(prev) > len(actions):
                            cmp = {"ok": False, "level": max(0, len(actions) - 1)}
                        else:
                            cmp = {"ok": True, "level": None}
            else:
                cmp = _compare_header_stack(actions, stack, card_db)
        if cmp.get("ok") is False:
            lv = cmp.get("level")
            lv = int(lv) if lv is not None else 0
            lv = max(0, min(lv, len(actions) - 1))
            sk_i = action_levels[lv]
            msg = ("entry_skeleton_mismatch[%d]: \u9aa8\u67b6\u5916\u5c42 %s \u4e0e\u5f53\u524d\u6808\u8bc1\u636e\uff08%s\uff09\u4e0d\u4e00\u81f4\uff1b"
                   "skeleton=%s\uff1b\u5f53\u524d prompt=%s\u3002\u8bf7\u628a entry \u6362\u5230\u5f53\u524d\u786e\u5b9e\u5728\u98de\u7684\u52a8\u4f5c\u5185\u90e8"
                   "\uff08\u6216\u5220\u6389 resume \u91cd\u65b0\u89c4\u5212\uff09" % (sk_i, _skeleton_display([actions[lv]], card_db),
                                                    src, display, prompt))
            return {"errors": [_entry_skeleton_error("entry_skeleton_mismatch", sk_i,
                                                    sk, actions[lv], msg,
                                                    observed=src,
                                                    evidence=evidence,
                                                    reason="outer scope chain contradicts current stack evidence",
                                                    card_db=card_db)],
                    "verified": False, "evidence": evidence,
                    "checked_levels": checked, "outer_unchecked": False,
                    "skeleton": sk, "skeleton_display": display}
        if cmp.get("ok") is True:
            checked += 1
            # Additive: record which stack adapter confirmed the skeleton (the
            # 2027-01-01 r14 P0 replay expects receipts + flow_resume_expect).
            if src not in evidence:
                evidence.append(src)
        else:
            outer_unchecked = True
    if phase_missing:
        outer_unchecked = True
    return {"errors": [], "verified": True, "evidence": evidence,
            "checked_levels": checked, "outer_unchecked": outer_unchecked,
            "skeleton": sk, "skeleton_display": display}


def entry_skeleton_errors(skeleton, ctx, card_db=None):
    """Error list wrapper for callers that only need reject reasons."""
    try:
        return list(entry_skeleton_check(skeleton, ctx, card_db=card_db).get("errors") or [])
    except Exception as exc:
        return [{"code": "entry_skeleton_check_error",
                 "message": type(exc).__name__ + ": " + str(exc)[:200],
                 "reason": "skeleton check internal error"}]



def resume_skeleton_errors(expect, text):
    """Validate a continuation file's executed scope skeleton.

    `expect` is the previous-plan context: {"flow_id": ..., "skeleton": [...],
    "resolution_cut": bool} for a flow_continue after a legal unknown cut, or
    {"skeleton": [...], "active_interrupt": true} for a replan while the active
    flow's innermost action is still resolving.  The skeleton written before
    the bare `resume` marker must equal that plan's trailing action chain
    (op + card identity only).
    Returns [] when the file has no skeleton (plain resume), when the text has
    syntax errors (already reported by the parser), or when it matches.
    """
    if not isinstance(text, str) or not flow_text.is_text_dsl(text):
        return []
    try:
        res = flow_text.parse_flow_text_with_map(text)
    except flow_text.FlowTextError:
        return []
    got = res.resume_skeleton or []
    if not got:
        return []
    first = got[0]
    line = int(first.get("line") or 1)
    col = int(first.get("column") or 1)
    lines = str(text).splitlines()
    snippet = lines[line - 1].rstrip("\r")[:300] if 0 < line <= len(lines) else ""

    def _err(code, message, reason, lineno=None, column=None):
        ln = int(lineno or line)
        cl = int(column or col)
        snip = lines[ln - 1].rstrip("\r")[:300] if 0 < ln <= len(lines) else ""
        return {"code": code, "message": message, "reason": reason,
                "line": ln, "column": cl, "snippet": snip}

    # Fast-fail a legacy/defective expected skeleton (bare op, no card name)
    # before demanding that the model match it.  Hand-written resume is already
    # rejected by the parser; this diagnostic is the fallback for old state.
    _missing = skeleton_identity_missing_errors(expect)
    if _missing:
        _m0 = _missing[0]
        e = _err(_m0.get("code"), _m0.get("message"), _m0.get("reason"))
        for _k in ("level", "expected"):
            if _k in _m0:
                e[_k] = _m0[_k]
        return [e]

    if not isinstance(expect, dict) or not expect:
        return [_err("resume_skeleton_no_previous",
                     "resume_skeleton[0]: 续写文件写了作用域骨架，但当前没有上一段 flow 的续写信息；"
                     "骨架只能用于紧接上一段 flow 的 resume 续写（不是新计划）",
                     "没有 flow_continue 上下文，无法校验作用域骨架")]
    if not expect.get("resolution_cut") and not expect.get("active_interrupt"):
        return [_err("resume_skeleton_not_cut",
                     "resume_skeleton[0]: 上一段 flow 不是在合法未知截断（resolution_cut）处结束，"
                     "当前也没有仍在中途结算的中断 flow（active_interrupt）；"
                     "当前没有可退出的嵌套作用域，不要保留骨架；手写 resume 渠道已关闭（动态 entry 才是续写渠道）",
                     "骨架只能表达未知截断或结算中断后当前仍在哪个嵌套 action/chain 作用域内")]
    prev = expect.get("skeleton") if isinstance(expect.get("skeleton"), list) else []
    _cmp = skeleton_compare(prev, got)
    if _cmp.get("ok"):
        return []
    diff = _cmp.get("diff")
    if diff is None or diff >= len(got):
        diff = max(0, len(got) - 1)
    ent = got[diff] if diff < len(got) else first
    return [_err("resume_skeleton_mismatch",
                 "resume_skeleton[%d]: 已执行作用域骨架与上一段 flow 的实际头部链不一致；"
                 "期望（上一段已执行链）：%s；文件骨架：%s。骨架中的 header 必须与原计划 op+卡名一致，"
                 "只省略已结算的 cost/effect/兄弟步骤，不能增删改嵌套层级"
                 % (diff, _skeleton_display(prev), _skeleton_display(got)),
                 "轮廓校验按 op + 卡名/卡号/name_contains 序列逐级匹配；不一致会破坏当前作用域定位",
                 ent.get("line"), ent.get("column"))]


def compile_flow_text(text, deck=None, card_db=None, deck_ids=None, obs=None,
                      path=None, validate=True, allow_short=False,
                      opponent_response=False, resume=None, entry=None,
                      macro_resolver=None, legacy_gate=None, require_verified=False,
                      subflow_resolver=None, subflow_max_depth=None,
                      subflow_max_steps=None):
    """Validate a ygo-flow/1 document written as JSON or ygo-flow-text/3.0.

    Text DSL is parsed to the same JSON doc and reported against its own
    source lines (line_map); JSON keeps the existing flow_locate locator.
    Returns {ok, path, flow_id, deck, sha256, errors, warnings, line_count,
    source_format}.  Never raises for malformed input.
    """
    out = {"ok": False, "path": path, "flow_id": None, "deck": None,
           "sha256": None, "errors": [], "warnings": [],
           "line_count": len(str(text or "").splitlines()),
           "short_plan": False, "short_path": None, "short_op": None,
           "source_format": "json", "text_version": None, "annotation_lines": [],
           "opponent_response": bool(opponent_response),
           "opponent_response_commit": False, "resume_entry": None,
           "macro_expansion": None, "macro_verified": None}
    # Additive (2026-12-31): truthful simulation level.  Static compile never
    # interprets card effects; the controller attaches a real OCGCORE result
    # (merge_engine_result) when a snapshot is available.
    out["simulation"] = core_dryrun.simulation_meta(None, "compile")
    if not isinstance(text, str) or not text.strip():
        out["errors"] = [{"code": "empty_file", "message": "flow 文件为空",
                          "reason": "先写入完整 ygo-flow/1 JSON 文档"}]
        return out
    out["source_format"] = "text" if flow_text.is_text_dsl(text) else "json"
    if out["source_format"] == "text":
        out["text_version"] = flow_text.text_version_of(text)
    doc, parse_errors, _fmt, line_map, annotation_lines, resume_entry, template_doc = _doc_from_source(
        text, flow_id=_flow_id_from_path(path), resume=resume, entry=entry,
        card_db=card_db)
    if parse_errors:
        out["errors"] = parse_errors
        return out
    # 3.0 bare-body text has no declaration shell: the session deck (provided by
    # the caller) fills the canonical doc.deck; a JSON/text doc that declares a
    # deck keeps it and validate_flow still checks the mismatch.
    if isinstance(doc, dict) and not doc.get("deck") and deck:
        doc["deck"] = deck
    # 2027-01-01 phase End/end split: bare `end` (no preceding explicit
    # `phase End`) expands to phase End + end at compile time (idempotent for
    # text sources already expanded by the parser).
    if isinstance(doc, dict):
        flow_engine.expand_end_sugar(doc)
    # 2027-01-01 T1: resolve @cards names to canonical ids before the doc hash
    # is taken (so sha covers the canonical meta the library will store).
    if isinstance(doc, dict) and isinstance(doc.get("meta"), dict):
        try:
            flow_engine.normalize_flow_meta_cards(doc.get("meta"), card_db)
        except Exception:
            pass
    # 2027-01-02 sub-flow RFC §1.5: inline call references (reference, not
    # copy) before macro expansion / validation.  The resolver (integrating host passes
    # the session def registry + active library) resolves cross-file local:
    # and lib: refs; same-file defs resolve without a resolver.  The source
    # text and library assets are never modified.
    if isinstance(doc, dict):
        if isinstance(doc.get("defs"), dict) and doc.get("defs"):
            out["defs"] = copy.deepcopy(doc.get("defs"))
        try:
            _has_calls = flow_subflow.has_calls(doc.get("steps"))
        except Exception:
            _has_calls = False
        if _has_calls:
            _sf = flow_subflow.expand_calls(
                doc, resolver=subflow_resolver, line_map=line_map,
                max_depth=(subflow_max_depth or flow_subflow.MAX_DEPTH_DEFAULT),
                max_steps=(subflow_max_steps or flow_subflow.MAX_STEPS_DEFAULT))
            if not _sf.get("ok"):
                _se = list(_sf.get("errors") or [])
                try:
                    if line_map is not None:
                        _se = flow_text.attach_locations(_se, text, line_map)
                    else:
                        _se = flow_locate.annotate_errors(_se, text, doc=doc)
                except Exception:
                    pass
                out["errors"] = _se[:40]
                out["ok"] = False
                return out
            if _sf.get("expanded"):
                doc = _sf.get("doc")
                if isinstance(_sf.get("line_map"), dict):
                    line_map = _sf.get("line_map")
                out["subflow_expansion"] = {"calls": _sf.get("provenance") or []}
    # 2027-01-01 spsummon macro expansion (compile-time only).  The
    # resolver (integrating hosts pass flow_macro.make_resolver) expands the macro into
    # canonical ops on the current snapshot (verified) or a static preview
    # (verified=false, not installable), and runs the legacy-flat gate for
    # authoring sources without macros.  Without a resolver a macro gets a
    # static preview; engine/runtime never see the macro op.
    _macro_res = None
    try:
        _has_macro = flow_macro.has_macros(doc)
    except Exception:
        _has_macro = False
    if macro_resolver is not None:
        try:
            _macro_res = macro_resolver({
                "doc": doc, "text": text, "line_map": line_map,
                "source_format": out["source_format"], "path": path,
                "card_db": card_db, "deck": deck, "deck_ids": deck_ids,
                "obs": obs, "allow_short": allow_short,
                "opponent_response": opponent_response, "legacy_gate": legacy_gate})
        except Exception as exc:
            _macro_res = {"ok": False, "doc": None, "line_map": None,
                          "errors": [{"code": "spsummon_unresolved",
                                      "message": "spsummon 宏解析器异常：" + type(exc).__name__,
                                      "reason": "spsummon 宏解析器异常"}],
                          "warnings": [], "macro_expansion": None, "verified": False}
    elif _has_macro:
        _macro_res = flow_macro.expand_static(doc, card_db=card_db, text=text, line_map=line_map)
    if isinstance(_macro_res, dict):
        if _macro_res.get("macro_expansion") is not None:
            out["macro_expansion"] = _macro_res.get("macro_expansion")
        _mw = list(_macro_res.get("warnings") or [])
        if _mw:
            out["macro_warnings"] = _mw[:20]
            out["warnings"] = (list(out.get("warnings") or []) + _mw)[:20]
        if _macro_res.get("legacy_flat"):
            out["legacy_flat"] = _macro_res.get("legacy_flat")
        if _macro_res.get("ok") and isinstance(_macro_res.get("doc"), dict):
            doc = _macro_res.get("doc")
            if isinstance(_macro_res.get("line_map"), dict):
                line_map = _macro_res.get("line_map")
            out["macro_verified"] = bool(_macro_res.get("verified"))
            if out.get("macro_expansion") is not None:
                out["expanded_doc"] = doc
                if isinstance(line_map, dict):
                    out["macro_line_map"] = line_map
        else:
            _me = list(_macro_res.get("errors") or [])
            if not _me:
                _me = [{"code": "spsummon_unresolved",
                        "message": "spsummon 宏展开失败（无错误详情）",
                        "reason": "spsummon 宏展开失败"}]
            try:
                if line_map is not None:
                    _me = flow_text.attach_locations(_me, text, line_map)
                else:
                    _me = flow_locate.annotate_errors(_me, text, doc=doc)
            except Exception:
                pass
            out["errors"] = _me[:20]
            out["ok"] = False
            return out
    out["annotation_lines"] = annotation_lines or []
    out["flow_id"] = doc.get("id") if isinstance(doc.get("id"), str) else None
    out["deck"] = doc.get("deck") if isinstance(doc.get("deck"), str) else None
    if isinstance(doc.get("meta"), dict):
        out["meta"] = copy.deepcopy(doc.get("meta"))
    out["sha256"] = flow_doc_sha256(doc)
    # Dynamic resume entry additive metadata (also present when validation fails).
    if isinstance(resume_entry, dict):
        resume_entry["skeleton_display"] = (_skeleton_display(
            resume_entry.get("skeleton") or [], card_db) or resume_entry.get("skeleton_display") or "")
        resume_entry["skeleton_depth"] = len(resume_entry.get("skeleton") or [])
        try:
            _td = copy.deepcopy(template_doc) if isinstance(template_doc, dict) else template_doc
            if isinstance(_td, dict) and not _td.get("deck") and deck:
                _td["deck"] = deck
            if isinstance(_td, dict):
                resume_entry["template_sha256"] = flow_doc_sha256(_td)
        except Exception:
            pass
        resume_entry["instantiated_sha256"] = out["sha256"]
        if (resume_entry.get("mode") == "dynamic"
                and out.get("source_format") == "json"):
            try:
                _idx = flow_locate.index_paths(text)
                for _h in (resume_entry.get("skeleton") or []):
                    if isinstance(_h, dict) and _h.get("path") and not _h.get("line"):
                        _loc = flow_locate.path_line(_h.get("path"), _idx)
                        if isinstance(_loc, tuple) and _loc[0]:
                            _h["line"] = int(_loc[0])
                            _h["column"] = int(_loc[1] or 1)
                        elif isinstance(_loc, int):
                            _h["line"] = int(_loc)
                if resume_entry.get("path") and resume_entry.get("line") is None:
                    _loc = flow_locate.path_line(resume_entry.get("path"), _idx)
                    if isinstance(_loc, tuple) and _loc[0]:
                        resume_entry["line"] = int(_loc[0])
                        resume_entry["column"] = int(_loc[1] or 1)
                    elif isinstance(_loc, int):
                        resume_entry["line"] = int(_loc)
                _er = resume_entry.setdefault("entry_resolved", {})
                _er["line"] = resume_entry.get("line")
                _er["column"] = resume_entry.get("column")
            except Exception:
                pass
        out["resume_entry"] = resume_entry

    def _ann(errs):
        if (isinstance(resume_entry, dict) and resume_entry.get("mode") == "dynamic"
                and line_map is None and isinstance(template_doc, dict)):
            return _annotate_entry_errors(errs, text, template_doc, resume_entry)
        return _annotate_errors(errs, text, doc=doc, dsl_map=line_map)
    # 2027-01-01 scope syntax (user ruling): a continuation/replan at a
    # resolution prompt must keep the action skeleton.  Text sources are
    # enforced by the parser (text_scope_violation).  Canonical JSON stays
    # loadable for stored assets (existing library flows keep working),
    # but on the allow_short continuation path a plain JSON doc with bare
    # top-level settlement prompt steps is rejected: use a dynamic entry
    # (instantiated suffix).  Hand-written resume (text or JSON resume
    # metadata) is rejected at source preparation and is NOT an exception here.
    if out.get("source_format") == "json" and allow_short:
        _dynamic_entry = (isinstance(resume_entry, dict)
                          and resume_entry.get("mode") == "dynamic")
        if not _dynamic_entry:
            try:
                _sv = flow_text.walk_settlement_scope_violations(doc)
            except Exception:
                _sv = []
            if _sv:
                out["errors"] = _ann(_sv)
                out["scope_violation"] = True
                return out
    # 2026-12-31 single_step_flow: a prompt-only flow is only allowed as a
    # continuation/replan at a resolution prompt with real-engine proof.
    # Record the shape so callers can enforce the engine proof after dryrun.
    try:
        _shape = flow_engine.plan_shape(doc, opponent_response=bool(opponent_response))
        out["short_plan"] = bool(_shape.get("trivial"))
        out["short_path"] = _shape.get("first_path")
        out["short_op"] = _shape.get("first_op")
        out["opponent_response_commit"] = bool(_shape.get("opponent_response_commit"))
    except Exception:
        pass
    if not validate:
        out["ok"] = True
        return out
    # 1) structural / card / type validation
    # Allowed card pool = deck .ydk + cards visible in the current observation.
    # A scenario-injected hand (e.g. 天声的服从 in a fixed practice hand) or a
    # card added to hand/field by an effect is legally nameable in a flow even
    # though it is not in the deck list; the real engine dryrun stays the
    # authority for whether the step is legal in this position.
    allowed_ids = deck_ids
    if allowed_ids is not None and isinstance(obs, dict) and obs:
        allowed_ids = set(allowed_ids) | flow_engine.obs_card_ids(obs)
    try:
        flow_engine.validate_flow(doc, deck=deck, card_db=card_db, deck_ids=allowed_ids,
                                  strict_completeness=True, allow_short=allow_short,
                                  allow_chain_only=bool(opponent_response))
    except flow_engine.FlowError as exc:
        raw = list(exc.errors or [])
        out["errors"] = _ann(raw)
        return out
    except Exception as exc:
        out["errors"] = [{"code": "validate_exception",
                          "message": type(exc).__name__,
                          "reason": "结构校验异常"}]
        return out
    # 2) static semantic checks (phase / zones / resources) from current obs
    try:
        res = flow_check.analyze_flow(doc, obs or {}, card_db=card_db)
    except Exception as exc:
        out["errors"] = [{"code": "flow_check_exception",
                          "message": type(exc).__name__,
                          "reason": "语义编译器异常"}]
        return out
    errs = _ann(res.get("errors") or [])
    warns = _ann(res.get("warnings") or [])
    # keep macro-expansion / legacy-gate warnings (set before validation)
    _pre_warns = list(out.get("warnings") or [])
    out["errors"] = errs[:40]
    out["warnings"] = (list(warns) + _pre_warns)[:20]
    out["ok"] = not out["errors"]
    if require_verified and out.get("macro_expansion") is not None and not out.get("macro_verified"):
        out["ok"] = False
        out["errors"] = (list(out.get("errors") or []) + [{
            "code": "spsummon_unverified",
            "message": "spsummon 宏还没有在当前对局快照上完成引擎引导展开（仅静态预览），不能提交/安装；"
                       "请先用有当前快照的 compile/dryrun 验证，或改用显式 select_card/place/effect_*/chain 写法",
            "reason": "spsummon 宏未由真实引擎验证"}])[:40]
    return out


def compile_flow_file(root, path, deck=None, card_db=None, deck_ids=None, obs=None,
                      allow_short=False, opponent_response=False,
                      resume=None, entry=None, macro_resolver=None, legacy_gate=None,
                      require_verified=False, subflow_resolver=None,
                      subflow_max_depth=None, subflow_max_steps=None):
    """Read a sandbox flow file and compile it (line-numbered errors)."""
    try:
        full, rel = flow_work.resolve_path(root, path)
    except flow_work.FlowWorkError as exc:
        return {"ok": False, "path": str(path), "flow_id": None, "deck": None,
                "sha256": None, "errors": [{"code": "flow_work",
                                            "message": str(exc)[:200],
                                            "reason": "沙箱路径非法"}],
                "warnings": [], "line_count": 0,
                "short_plan": False, "short_path": None, "short_op": None,
                "simulation": core_dryrun.simulation_meta(None, "compile")}
    if not os.path.isfile(full):
        return {"ok": False, "path": rel, "flow_id": None, "deck": None,
                "sha256": None, "errors": [{"code": "not_found",
                                            "message": "flow 文件不存在: " + rel,
                                            "reason": "先用 flow_write 创建或 flow_list 查看可用文件"}],
                "warnings": [], "line_count": 0,
                "short_plan": False, "short_path": None, "short_op": None,
                "simulation": core_dryrun.simulation_meta(None, "compile")}
    try:
        with open(full, "r", encoding="utf-8") as f:
            text = f.read()
    except Exception as exc:
        return {"ok": False, "path": rel, "flow_id": None, "deck": None,
                "sha256": None, "errors": [{"code": "read_failed",
                                            "message": type(exc).__name__,
                                            "reason": "读取失败"}],
                "warnings": [], "line_count": 0,
                "short_plan": False, "short_path": None, "short_op": None,
                "simulation": core_dryrun.simulation_meta(None, "compile")}
    _gate = legacy_gate
    if _gate is None:
        # canonical library flows (copied under library/) are never
        # authoring sources: skip the legacy-flat gate for them.
        _gate = not str(rel).replace("\\", "/").startswith("library/")
    out = compile_flow_text(text, deck=deck, card_db=card_db, deck_ids=deck_ids,
                            obs=obs, path=rel, allow_short=allow_short,
                            opponent_response=opponent_response,
                            resume=resume, entry=entry,
                            macro_resolver=macro_resolver, legacy_gate=_gate,
                            require_verified=require_verified,
                            subflow_resolver=subflow_resolver,
                            subflow_max_depth=subflow_max_depth,
                            subflow_max_steps=subflow_max_steps)
    # 2027-01-01: persist the engine-verified macro expansion next to the work
    # source so work loaders / install / library promotion consume the expanded
    # canonical doc (never the macro) for this exact source revision.
    try:
        if (isinstance(out, dict) and out.get("macro_verified")
                and isinstance(out.get("expanded_doc"), dict)
                and isinstance(out.get("macro_expansion"), dict)):
            flow_work.write_macro_cache(root, rel, text, out.get("expanded_doc"),
                                       out.get("macro_expansion"),
                                       out.get("macro_line_map"), resume=resume, entry=entry)
    except Exception:
        pass
    return out


def enforce_short_plan_engine(comp, dr=None, text=None, doc=None):
    """A short (prompt-only) continuation is legal only with engine proof.

    2026-12-31: a flow with no committed action op is accepted only when it is
    a continuation/replan submitted at a resolution prompt AND the real-engine
    dryrun proves it advances the interrupted action to settlement (flow_success
    -> back to select_idle/select_battle/duel_end, or a legal unknown cut that
    sets continuation_required).  Without that proof the short flow is rejected
    with single_step_flow; this is the only exception to the multi-step rule.
    """
    if not isinstance(comp, dict) or not comp.get("short_plan"):
        return comp
    if not comp.get("ok"):
        return comp
    # 2027-01-02 sub-flow RFC §1.1: a def-only container is a library template,
    # not a short continuation submission.  Compile feedback stays green (defs
    # register on success); executing it as a main flow is refused at install.
    if comp.get("defs") and not comp.get("short_op"):
        return comp
    ok_engine = False
    if isinstance(dr, dict) and dr.get("available"):
        try:
            ok_engine = bool(core_dryrun.flow_success(dr))
        except Exception:
            ok_engine = False
    if ok_engine:
        comp["short_plan_verified"] = True
        return comp
    out = dict(comp)
    err = {"code": "single_step_flow",
           "message": ("短 flow（只回答结算提示、不含动作 op；op=%s）只能作为未知截断/中断后的续写，"
                       "并且必须由真实引擎 dryrun 证明它把中断的动作推进到结算完成；"
                       "当前未运行真实引擎或未能证明结算完成。请改为提交完整多步计划"
                       "（至少包含一个动作 op 及其结算 follow）。" % (comp.get("short_op") or "?")),
           "reason": "短续写 flow 缺少真实引擎的结算完成证明",
           "path": ((str(comp.get("short_path") or "steps")) + ".op"),
           "step": None}
    errs = [err]
    if text and doc is not None:
        errs = _annotate_errors(errs, text, doc=doc, dsl_map=_dsl_map_for(text, doc))
    out["errors"] = (list(out.get("errors") or []) + errs)[:40]
    out["ok"] = False
    return out


def merge_engine_result(comp, dr, text=None, doc=None, stage="compile"):
    """Merge a real core dryrun into a compile/dryrun result (additive fields).

    * comp["simulation"] = truthful level (core / degraded / static)
    * comp["dryrun"] = compact post-settlement state/trace when the engine ran
    * engine errors are line-numbered (same annotate_errors as static errors) and
      make comp["ok"]=False: an action the real engine rejected is an error, not a
      warning.  Engine warnings stay in comp["engine_warnings"].
    """
    out = dict(comp or {})
    out["simulation"] = core_dryrun.simulation_meta(dr, stage)
    if not isinstance(dr, dict):
        return out
    dsl_map = _dsl_map_for(text, doc)
    if dr.get("available"):
        errs = list(dr.get("errors") or [])
        if errs:
            if text and doc is not None:
                errs = _annotate_errors(errs, text, doc=doc, dsl_map=dsl_map)
            out["engine_errors"] = errs[:20]
            out["errors"] = (list(out.get("errors") or []) + errs)[:40]
            out["ok"] = False
        if dr.get("warnings"):
            warns = list(dr.get("warnings") or [])
            if text and doc is not None:
                warns = _annotate_errors(warns, text, doc=doc, dsl_map=dsl_map)
            out["engine_warnings"] = warns[:20]
            # Card-reference ambiguity is a compile/dryrun warning (never an
            # error): surface it in the normal warnings list with its 1-based
            # source line so the author sees the zone/index hint.
            _amb = [w for w in warns if isinstance(w, dict)
                    and w.get("code") in ("card_ref_ambiguous",)]
            if _amb:
                out["warnings"] = (list(out.get("warnings") or []) + _amb)[:20]
        # 2026-12-31 minimal-flow rule: an activate must advance to resolution
        # completion, or legally cut after unknown information was actually
        # introduced (drawn card identity / opponent hidden choice).  The real
        # engine verdict overrides fallback declarations.
        if dsl_map is not None:
            # core_dryrun annotates via flow_locate's JSON index; annotate the
            # resolution errors ourselves from the text line_map instead.
            core_dryrun.attach_resolution(out, dr, text=None, doc=doc)
            if out.get("errors"):
                out["errors"] = _annotate_errors(out["errors"], text, doc=doc,
                                                  dsl_map=dsl_map)[:40]
            if out.get("engine_errors"):
                out["engine_errors"] = _annotate_errors(out["engine_errors"], text,
                                                        doc=doc, dsl_map=dsl_map)[:20]
        else:
            core_dryrun.attach_resolution(out, dr, text=text, doc=doc)
        if out.get("resolution") and out["resolution"].get("pending"):
            out["pending_resolution"] = True
            if out["resolution"].get("continuation_required"):
                out["continuation_required"] = True
        comp2 = core_dryrun.compact(dr.get("result") or {})
        comp2["simulation"] = out["simulation"]
        # 2027-01-01: the compact dryrun summary must keep source lines too.
        # (public_issue preserves line/column/snippet; annotate the raw engine
        # issues that compact() just carried over.)
        if text and doc is not None:
            if comp2.get("errors"):
                comp2["errors"] = _annotate_errors(
                    comp2.get("errors"), text, doc=doc, dsl_map=dsl_map)
            if comp2.get("warnings"):
                comp2["warnings"] = _annotate_errors(
                    comp2.get("warnings"), text, doc=doc, dsl_map=dsl_map)
        out["dryrun"] = comp2
    elif dr.get("degraded"):
        out["dryrun_degraded"] = dr.get("degraded")
    return out


def compact_errors(errors, limit=8):
    """Errors -> short strings for LLM feedback (with line + snippet + reason)."""
    return [flow_locate.format_error(e)[:400] for e in (errors or [])[:limit]]
