# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
# -*- coding: utf-8 -*-
"""Control-flow try/any probe orchestration (RFC 20270102-flow-subflow-experience §2).

Pure stdlib.  The engine never sees call/try/any nodes: candidate docs are
concrete steps built by replacing the probed node with a candidate branch
(prefix executes first in the simulation; remaining control nodes are
provisionally concretized with their first branch).  Engine access is injected
as probe_fn(candidate_doc) -> {ok, errors, snapshot_sha256, degraded?} by the
integrating host (for example ygo_flow.core_dryrun.check_flow on one shared snapshot).

Feasibility = compile static ok + real-engine dryrun ok (_dryrun_result_ok or
a legal unknown cut: resolution.pending + continuation_required).  Probing is
side-effect free; selections are snapshot-relative (snapshot_sha256 recorded,
no global verified claim).
"""
import copy
import re
import time

CONTROL_OPS = ("try", "any")
MAX_BRANCHES = 8
MAX_PROBES_DEFAULT = 8
BUDGET_MS_DEFAULT = 4000

_PATH_TOKEN = re.compile(r"^([A-Za-z_]+)(?:\[(\d+)\])?$")


def is_control(step):
    return isinstance(step, dict) and step.get("op") in CONTROL_OPS


def try_any_inner(step):
    """try wrapping exactly one any = the try any composite (RFC §2.1)."""
    if isinstance(step, dict) and step.get("op") == "try":
        steps = step.get("steps")
        if (isinstance(steps, list) and len(steps) == 1
                and isinstance(steps[0], dict) and steps[0].get("op") == "any"):
            return steps[0]
    return None


def _branch_candidates(any_step):
    out = []
    for b in (any_step.get("branches") or []):
        if not isinstance(b, dict):
            continue
        if b.get("op") == "call":
            out.append({"ref": b.get("ref"), "steps": None})
        elif isinstance(b.get("steps"), list):
            out.append({"ref": b.get("_ref") or b.get("ref"),
                        "steps": copy.deepcopy(b["steps"])})
    return out


def node_candidates(step):
    """(kind, candidates) for a control node; kind = try|any|try_any.

    candidates = [{ref, steps}] in priority order.  steps=None marks an
    unexpanded template call (the caller must expand calls before probing).
    """
    if not is_control(step):
        return None, []
    inner = try_any_inner(step)
    if inner is not None:
        return "try_any", _branch_candidates(inner)
    if step.get("op") == "try":
        body = step.get("body")
        if isinstance(body, dict) and body.get("op") == "call":
            return "try", [{"ref": body.get("ref"), "steps": None}]
        steps = step.get("steps")
        return "try", [{"ref": step.get("_ref"),
                        "steps": copy.deepcopy(steps) if isinstance(steps, list) else None}]
    return "any", _branch_candidates(step)


def _walk_containers(step):
    """Yield (key, list) child sequences, including control containers."""
    for key in ("follow", "then", "else", "steps", "pre_steps", "default"):
        v = step.get(key)
        if isinstance(v, list):
            yield key, v
    cases = step.get("cases")
    if isinstance(cases, list):
        for ci, case in enumerate(cases):
            if isinstance(case, dict) and isinstance(case.get("steps"), list):
                yield "cases[%d].steps" % ci, case["steps"]
    body = step.get("body")
    if isinstance(body, dict):
        yield "body", [body]
    branches = step.get("branches")
    if isinstance(branches, list):
        for bi, b in enumerate(branches):
            if isinstance(b, dict) and isinstance(b.get("steps"), list):
                yield "branches[%d].steps" % bi, b["steps"]


def assign_ctrl_ids(doc):
    """Tag every control node (pre-order, incl. nested branch nodes) with a
    stable runtime-only _ctrl_id so selections survive path shifts caused by
    earlier splices.  Mutates doc in place; returns it."""
    n = [0]

    def walk(steps):
        if not isinstance(steps, list):
            return
        for s in steps:
            if not isinstance(s, dict):
                continue
            if is_control(s):
                s["_ctrl_id"] = "c%d" % n[0]
                n[0] += 1
            for _key, seq in _walk_containers(s):
                walk(seq)

    if isinstance(doc, dict):
        walk(doc.get("steps"))
    return doc


def first_control_node(doc):
    """Pre-order first unresolved try/any node -> {path, step} or None.
    A try any composite is one node; nodes nested inside branches surface
    only after their parent is resolved (selection inlines them)."""

    def walk(steps, prefix):
        if not isinstance(steps, list):
            return None
        for i, s in enumerate(steps):
            if not isinstance(s, dict):
                continue
            p = "%s[%d]" % (prefix, i)
            if is_control(s):
                return {"path": p, "step": s}
            for key, seq in _walk_containers(s):
                r = walk(seq, p + "." + key)
                if r:
                    return r
        return None

    if not isinstance(doc, dict):
        return None
    return walk(doc.get("steps"), "steps")


def _strip_runtime(obj):
    if isinstance(obj, dict):
        return dict((k, _strip_runtime(v)) for k, v in obj.items()
                    if not str(k).startswith("_"))
    if isinstance(obj, list):
        return [_strip_runtime(x) for x in obj]
    return obj


def _concretize_step(s):
    """One step -> list of concrete steps (control nodes replaced by their
    first candidate branch, recursively; provisional, unprobed)."""
    if not isinstance(s, dict):
        return [copy.deepcopy(s)]
    if is_control(s):
        _kind, cands = node_candidates(s)
        for c in cands:
            if isinstance(c.get("steps"), list):
                return concretize(c["steps"])
        return []
    cp = copy.deepcopy(s)
    for key in ("follow", "then", "else", "steps", "pre_steps", "default"):
        if isinstance(cp.get(key), list):
            cp[key] = concretize(cp[key])
    if isinstance(cp.get("cases"), list):
        for case in cp["cases"]:
            if isinstance(case, dict) and isinstance(case.get("steps"), list):
                case["steps"] = concretize(case["steps"])
    if isinstance(cp.get("branches"), list):
        nb = []
        for b in cp["branches"]:
            if isinstance(b, dict) and isinstance(b.get("steps"), list):
                b2 = copy.deepcopy(b)
                b2["steps"] = concretize(b["steps"])
                nb.append(b2)
            else:
                nb.append(copy.deepcopy(b))
        cp["branches"] = nb
    return [cp]


def concretize(steps):
    out = []
    for s in (steps or []):
        out.extend(_concretize_step(s))
    return out


def _replace_at(doc, path, steps):
    """Splice steps into the sequence position addressed by path."""
    tokens = str(path).split(".")
    obj = doc
    for tok in tokens[:-1]:
        m = _PATH_TOKEN.match(tok)
        if not m:
            raise ValueError("bad control path %r" % path)
        key, idx = m.group(1), m.group(2)
        obj = obj[key]
        if idx is not None:
            obj = obj[int(idx)]
    m = _PATH_TOKEN.match(tokens[-1])
    if not m or m.group(2) is None:
        raise ValueError("bad control path tail %r" % path)
    key, idx = m.group(1), int(m.group(2))
    seq = obj[key]
    seq[idx:idx + 1] = list(steps)


def candidate_doc(doc, path, cand_steps):
    """Whole expanded doc with the node at path replaced by cand_steps; every
    other control node provisionally concretized (first branch).  The result
    contains concrete steps only (engine contract §5); runtime keys stripped."""
    d = copy.deepcopy(doc)
    _replace_at(d, path, copy.deepcopy(cand_steps))
    d["steps"] = concretize(d.get("steps"))
    d.pop("defs", None)
    return _strip_runtime(d)


def _line_of(line_map, path):
    if isinstance(line_map, dict):
        v = line_map.get(path)
        if isinstance(v, (tuple, list)) and v:
            return int(v[0])
        if isinstance(v, int):
            return v
    return None


def probe_node(node, probe_fn, max_probes=MAX_PROBES_DEFAULT,
               budget_ms=BUDGET_MS_DEFAULT, full=False):
    """Probe one control node (RFC §2.3/§2.4).  node = {path, step, doc,
    line?}.  probe_fn(cand_doc) -> {ok, errors, snapshot_sha256?, degraded?}.
    Short-circuits on the first feasible candidate unless full=True; bounds:
    <=max_probes dryruns and <=budget_ms wall clock per node."""
    kind, cands = node_candidates(node["step"])
    t0 = time.perf_counter()
    branches = []
    selected = None
    probes = 0
    exhausted = False
    snap_sha = None
    degraded = None
    for ci, c in enumerate(cands):
        if probes >= max_probes or (time.perf_counter() - t0) * 1000 >= budget_ms:
            exhausted = True
            branches.append({"ref": c.get("ref"), "ok": False, "errors": [],
                             "unprobed_budget": True})
            continue
        if not isinstance(c.get("steps"), list):
            branches.append({"ref": c.get("ref"), "ok": False,
                             "errors": [{"code": "call_unexpanded",
                                         "message": "分支 call 未展开：编译期应先展开 call 再探测"}],
                             "unprobed_budget": False})
            continue
        cand = candidate_doc(node["doc"], node["path"], c["steps"])
        probes += 1
        try:
            verdict = probe_fn(cand) or {}
        except Exception as exc:
            verdict = {"ok": False, "errors": [{"code": "probe_error",
                                                "message": (type(exc).__name__ + ": " + str(exc))[:200]}]}
        ok = bool(verdict.get("ok"))
        errs = list(verdict.get("errors") or [])
        if verdict.get("snapshot_sha256"):
            snap_sha = verdict["snapshot_sha256"]
        if verdict.get("degraded"):
            degraded = str(verdict["degraded"])[:140]
        branches.append({"ref": c.get("ref"), "ok": ok, "errors": errs[:8],
                         "unprobed_budget": False})
        if ok and selected is None:
            selected = ci
            if not full:
                for c2 in cands[ci + 1:]:
                    branches.append({"ref": c2.get("ref"), "ok": False,
                                     "errors": [], "unprobed_budget": False,
                                     "skipped_short_circuit": True})
                break
        if degraded:
            break
    wall = int((time.perf_counter() - t0) * 1000)
    return {"path": node["path"], "line": node.get("line"), "kind": kind,
            "ctrl_id": node["step"].get("_ctrl_id"),
            "selected": selected, "branches": branches, "probes_used": probes,
            "wall_ms": wall, "budget_exhausted": bool(exhausted),
            "snapshot_sha256": snap_sha, "degraded": degraded}


def _node_error(code, node, rep):
    fails = []
    for bi, b in enumerate(rep.get("branches") or []):
        if b.get("ok"):
            continue
        if b.get("unprobed_budget"):
            fails.append("分支%d(%s): 预算耗尽未探" % (bi + 1, b.get("ref") or "inline"))
            continue
        msgs = "; ".join(str(e.get("message") or e.get("code") or "")
                         for e in (b.get("errors") or [])[:3])
        fails.append("分支%d(%s): %s" % (bi + 1, b.get("ref") or "inline", msgs or "不可行"))
    what = ("any 预算耗尽仍无可行分支" if code == "any_probe_budget_exhausted"
            else "any 所有分支都不可行")
    msg = ("%s（第 %s 行）：%s。请改写分支或场况假设；try 包 any 可改为全不可行时跳过。"
           % (what, rep.get("line") or "?", "；".join(fails) or "无分支详情"))
    return {"code": code, "message": msg, "reason": what,
            "path": node["path"], "line": rep.get("line"),
            "branches": rep.get("branches")}


def probe_doc(doc, probe_fn, max_probes=MAX_PROBES_DEFAULT,
              budget_ms=BUDGET_MS_DEFAULT, full=False, line_map=None):
    """Compile-time orchestration: resolve every control node in document
    order on ONE shared snapshot (probe_fn closes over it).  Returns
    {verified, nodes, resolved_doc, selections, errors, skipped}.

    any with no feasible branch -> any_no_feasible_branch (or
    any_probe_budget_exhausted) error; try/try_any with none -> legal skip
    (recorded with reasons).  A degraded probe verdict (engine lost mid-way)
    stops orchestration with verified=False."""
    work = copy.deepcopy(doc)
    nodes, selections, errors, skipped = [], [], [], []
    verified = True
    guard = 0
    while guard < 256:
        guard += 1
        found = first_control_node(work)
        if found is None:
            break
        found["doc"] = work
        found["line"] = _line_of(line_map, found["path"])
        rep = probe_node(found, probe_fn, max_probes, budget_ms, full)
        nodes.append(rep)
        kind, sel = rep["kind"], rep["selected"]
        if rep.get("degraded"):
            verified = False
        if sel is None:
            if kind == "any":
                code = ("any_probe_budget_exhausted" if rep["budget_exhausted"]
                        else "any_no_feasible_branch")
                errors.append(_node_error(code, found, rep))
                _replace_at(work, found["path"], [])
                continue
            reason = ("budget_exhausted" if rep["budget_exhausted"]
                      else "no_feasible_branch")
            skipped.append({"path": found["path"], "line": rep["line"],
                            "kind": kind, "ctrl_id": rep.get("ctrl_id"),
                            "reason": reason, "branches": rep.get("branches")})
            selections.append({"path": found["path"], "line": rep["line"],
                               "kind": kind, "ctrl_id": rep.get("ctrl_id"),
                               "selected": None, "skipped": True,
                               "reason": reason})
            _replace_at(work, found["path"], [])
            continue
        cands = node_candidates(found["step"])[1]
        steps = cands[sel]["steps"]
        selections.append({"path": found["path"], "line": rep["line"],
                           "kind": kind, "ctrl_id": rep.get("ctrl_id"),
                           "selected": sel, "ref": cands[sel].get("ref")})
        _replace_at(work, found["path"], copy.deepcopy(steps))
    work["steps"] = concretize(work.get("steps"))
    work.pop("defs", None)
    return {"verified": verified, "nodes": nodes, "resolved_doc": work,
            "selections": selections, "errors": errors, "skipped": skipped}


def selection_for(node, selections):
    """Runtime fallback: the compile-time selection for a control node,
    matched by its stable _ctrl_id (paths shift as earlier nodes splice)."""
    cid = node.get("_ctrl_id") if isinstance(node, dict) else None
    if cid is None:
        return None
    for s in (selections or []):
        if isinstance(s, dict) and s.get("ctrl_id") == cid:
            return s
    return None


def fallback_steps(node, selection=None):
    """No-engine runtime fallback (RFC §2.3): compile-time selection when
    recorded; otherwise any -> first branch, try -> its body.  Returns
    (steps, degraded_reason|None).  steps=None means skip (try infeasible)."""
    kind, cands = node_candidates(node)
    if isinstance(selection, dict):
        if selection.get("skipped") or selection.get("selected") is None:
            if kind == "any":
                first = cands[0]["steps"] if cands and isinstance(cands[0].get("steps"), list) else []
                return first, "compile_skip_any_first"
            return None, "compile_skip"
        sel = int(selection.get("selected") or 0)
        if 0 <= sel < len(cands) and isinstance(cands[sel].get("steps"), list):
            return cands[sel]["steps"], None
    for c in cands:
        if isinstance(c.get("steps"), list):
            return c["steps"], "no_engine_first_branch"
    return [], "no_engine_unexpanded"
