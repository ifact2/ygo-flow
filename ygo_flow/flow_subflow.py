# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Sub-flow def/call resolution and expansion (RFC 20270102-flow-subflow-experience §1).

Reference, not copy: `call` resolves a name to a def body and inlines it for
validation/execution.  The caller source file never contains the callee text;
the library asset is never modified.  local: resolves against the session def
registry (plus same-file defs); lib: resolves against the latest active library
revision (no revision pinning).  The main flow can never be a call target.
"""
import copy
import hashlib
import json
import re

DEF_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
FLOW_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$")
MAX_DEPTH_DEFAULT = 8
MAX_STEPS_DEFAULT = 2048

# Step containers walked during expansion (phase-2 try/any included so the
# walker does not need revisiting: body = try child step, branches = any).
_CHILD_LIST_KEYS = ("follow", "then", "else", "steps", "pre_steps", "default")


def parse_ref(ref):
    """Parse a call ref -> (info, error_code).  info.kind = local|lib."""
    if not isinstance(ref, str) or not ref.strip():
        return None, "call_ref_invalid"
    ref = ref.strip()
    if ref.startswith("local:"):
        name = ref[len("local:"):]
        if not DEF_NAME_RE.match(name):
            return None, "call_ref_invalid"
        return {"kind": "local", "name": name, "ref": ref}, None
    if ref.startswith("lib:"):
        parts = ref[len("lib:"):].split("/")
        if len(parts) == 2 and all(parts):
            return None, "lib_ref_missing_def"
        if len(parts) != 3:
            return None, "call_ref_invalid"
        deck, fid, dname = parts
        if (not deck or len(deck) > 80 or "/" in deck or "\\" in deck
                or ".." in deck or ":" in deck):
            return None, "call_ref_invalid"
        if not FLOW_ID_RE.match(fid) or not DEF_NAME_RE.match(dname):
            return None, "call_ref_invalid"
        return {"kind": "lib", "deck": deck, "flow_id": fid,
                "def_name": dname, "ref": ref}, None
    return None, "call_ref_invalid"


def def_sha256(steps):
    return hashlib.sha256(json.dumps(steps, sort_keys=True,
                                   ensure_ascii=False).encode("utf-8")).hexdigest()


def _iter_child_seqs(step):
    """Yield (key, list) child step sequences of a step (container walk)."""
    for key in _CHILD_LIST_KEYS:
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
        yield "branches", branches


def has_calls(steps):
    """True when any call node appears in a step tree (main flow)."""
    if not isinstance(steps, list):
        return False
    for step in steps:
        if not isinstance(step, dict):
            continue
        if step.get("op") == "call":
            return True
        for _key, seq in _iter_child_seqs(step):
            if has_calls(seq):
                return True
    return False


def _err(code, message, path, reason=""):
    return {"code": code, "message": message, "reason": reason or message,
            "path": path}


class _Expander(object):
    def __init__(self, doc, resolver, line_map, max_depth, max_steps):
        self.doc = doc
        self.resolver = resolver
        self.line_map = line_map or {}
        self.max_depth = max_depth
        self.max_steps = max_steps
        self.errors = []
        self.provenance = []
        self.new_map = {}
        self.count = 0
        self.same_file = {}
        defs = doc.get("defs")
        if isinstance(defs, dict):
            for name, d in defs.items():
                if isinstance(d, dict) and isinstance(d.get("steps"), list):
                    self.same_file[name] = d

    def _loc(self, path, fallback=None):
        v = self.line_map.get(path)
        if isinstance(v, (tuple, list)) and len(v) >= 2:
            return (int(v[0]), int(v[1]))
        return fallback

    def _resolve(self, info, call_path, stack):
        """-> (body_steps, source_info, body_loc_base) or None on error."""
        if info["kind"] == "local":
            name = info["name"]
            d = self.same_file.get(name)
            if isinstance(d, dict):
                return (d.get("steps"),
                        {"source_path": "<this_file>", "line": d.get("line"),
                         "def_name": name},
                        "defs.%s.steps" % name)
            got = self.resolver.local(name) if self.resolver is not None else None
            if not isinstance(got, dict) or not isinstance(got.get("steps"), list):
                avail = sorted(self.same_file.keys())
                if self.resolver is not None:
                    try:
                        avail = sorted(set(avail) | set(self.resolver.names()))
                    except Exception:
                        pass
                self.errors.append(_err(
                    "local_def_not_found",
                    "call local:%s 未找到：本局会话注册表没有该 def（可用：%s）。"
                    "def 须先写在某个 flow 文件顶层并编译通过；跨文件复用走会话级注册表"
                    % (name, ", ".join(avail) or "（空）"), call_path));
                return None
            return (got.get("steps"),
                    {"source_path": got.get("source_path"), "line": got.get("line"),
                     "def_name": name}, None)
        if self.resolver is None:
            self.errors.append(_err(
                "call_resolver_required",
                "call %s 需要会话/库解析器（跨文件 local 与 lib 引用只能在对局会话内解析）"
                % info["ref"], call_path));
            return None
        got = self.resolver.lib(info["deck"], info["flow_id"], info["def_name"])
        if not isinstance(got, dict):
            self.errors.append(_err("lib_flow_not_found",
                                    "call %s 解析失败：库不可用" % info["ref"], call_path));
            return None
        if got.get("error"):
            code = str(got["error"])
            msgs = {
                "lib_flow_not_found": "库中没有 flow %s/%s（active revision）"
                                      % (info["deck"], info["flow_id"]),
                "lib_def_not_found": "库 flow %s/%s 没有 def %s"
                                     % (info["deck"], info["flow_id"], info["def_name"]),
                "lib_def_unavailable": "库资产 %s/%s 已 deprecated/retired，其 def 不可 call"
                                       % (info["deck"], info["flow_id"]),
                "lib_def_invalid": "库 def %s 体违反约束（禁 phase/end 等）" % info["ref"],
            }
            self.errors.append(_err(code, "call %s：%s" % (info["ref"],
                                                          msgs.get(code, code)), call_path));
            return None
        return (got.get("steps"),
                {"source_ref": info["ref"], "line": got.get("line"),
                 "deck": info["deck"], "flow_id": info["flow_id"],
                 "def_name": info["def_name"], "sha256": got.get("sha256")}, None)

    def _expand_call(self, step, old_p, stack, site_loc):
        """Resolve + expand ONE call node (RFC 20270102 §1.5 / §2.2).

        Returns (body_steps, body_locs, provenance) or None on error (already
        recorded in self.errors).  body_locs are relative "[j]..." paths so
        the caller rebases them into its own sequence/container shape.
        """
        call_loc = self._loc(old_p, site_loc)
        info, code = parse_ref(step.get("ref"))
        if code:
            msg = ("call 引用格式非法：%r（应为 local:<name> 或 "
                   "lib:<deck>/<flow_id>/<def_name>）" % step.get("ref"))
            if code == "lib_ref_missing_def":
                msg = ("call %r 缺 def 段：主 flow 不可被 call；整文件执行用 "
                       "library:<deck>/<id> 提交，call 必须指名 def"
                       % step.get("ref"))
            self.errors.append(_err(code, msg, old_p))
            return None
        key = info["ref"]
        if key in stack:
            self.errors.append(_err(
                "call_cycle_detected",
                "call 引用环：%s（栈：%s）" % (key, " -> ".join(stack + [key])),
                old_p))
            return None
        if len(stack) + 1 > self.max_depth:
            self.errors.append(_err(
                "call_depth_exceeded",
                "call 嵌套超过深度上限 %d（栈：%s）"
                % (self.max_depth, " -> ".join(stack + [key])), old_p))
            return None
        resolved = self._resolve(info, old_p, stack)
        if resolved is None:
            return None
        body, src, body_base = resolved
        body_steps, body_locs = self.walk_seq(
            body, body_base or "", "", stack + [key],
            site_loc=call_loc if body_base is None else None)
        prov = {
            "ref": key, "kind": info["kind"],
            "deck": info.get("deck"), "flow_id": info.get("flow_id"),
            "def_name": info.get("def_name") or info.get("name"),
            "def_sha256": src.get("sha256") or def_sha256(body),
            "source_path": src.get("source_path"),
            "source_ref": src.get("source_ref"),
            "def_line": src.get("line"),
            "path": old_p,
            "line": (call_loc or (1, 1))[0],
            "expanded_steps": len(body_steps),
        }
        return body_steps, body_locs, prov

    def _rebasing(self, locs, out_len, rel_map):
        """Rebase relative "[j]..." locs into a container prefix."""
        for rel, loc in rel_map.items():
            if rel == "":
                continue
            m = re.match(r"^\[(\d+)\](.*)$", rel)
            if not m:
                continue
            locs["[%d]%s" % (out_len + int(m.group(1)), m.group(2))] = loc
    def walk_seq(self, steps, old_prefix, new_prefix, stack, site_loc=None):
        """Expand a step sequence.  Returns (new_steps, locs) where locs maps
        relative paths ("[k]", "[k].follow[j]"...) to (line, col) locations.
        site_loc: location for steps whose source is external (cross-file/lib).
        """
        out = []
        locs = {}
        if not isinstance(steps, list):
            return out, locs
        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                out.append(step)
                continue
            old_p = "%s[%d]" % (old_prefix, i)
            op = step.get("op")
            if op == "call":
                got = self._expand_call(step, old_p, stack, site_loc)
                if got is None:
                    continue
                body_steps, body_locs, prov = got
                self._rebasing(locs, len(out), body_locs)
                out.extend(body_steps)
                self.count += len(body_steps)
                self.provenance.append(prov)
                if self.count > self.max_steps:
                    self.errors.append(_err(
                        "call_expansion_too_large",
                        "call 展开后步骤总数超过上限 %d" % self.max_steps, old_p))
                continue
            if op in ("try", "any"):
                # 2027-01-02 control-flow RFC §2.2 expanded canonical:
                # try body call -> {"op":"try","steps":[...]}; any branch call
                # -> {"steps":[...]} (engine/probes only see concrete steps).
                cp = copy.deepcopy(step)
                loc = self._loc(old_p, site_loc)
                if loc:
                    locs["[%d]" % len(out)] = loc
                self.count += 1
                if op == "try":
                    body = step.get("body")
                    if isinstance(body, dict):
                        cp.pop("body", None)
                        if body.get("op") == "call":
                            got = self._expand_call(body, old_p + ".body", stack, site_loc)
                            if got is not None:
                                bsteps, blocs, prov = got
                                cp["steps"] = bsteps
                                cp["_ref"] = body.get("ref")
                                self.count += len(bsteps)
                                self.provenance.append(prov)
                                for rel, l2 in blocs.items():
                                    if rel:
                                        locs["[%d].steps%s" % (len(out), rel)] = l2
                        else:
                            nb, nl = self.walk_seq([body], old_p + ".body", "", stack, site_loc)
                            cp["steps"] = nb
                            for rel, l2 in nl.items():
                                if rel:
                                    locs["[%d].steps%s" % (len(out), rel)] = l2
                    if isinstance(step.get("steps"), list):
                        nb, nl = self.walk_seq(step["steps"], old_p + ".steps", "", stack, site_loc)
                        cp["steps"] = nb
                        for rel, l2 in nl.items():
                            if rel:
                                locs["[%d].steps%s" % (len(out), rel)] = l2
                else:
                    branches = step.get("branches")
                    if isinstance(branches, list):
                        nb = []
                        for j, b in enumerate(branches):
                            if not isinstance(b, dict):
                                nb.append(b)
                                continue
                            b_old = "%s.branches[%d]" % (old_p, j)
                            if b.get("op") == "call":
                                got = self._expand_call(b, b_old, stack, site_loc)
                                if got is None:
                                    nb.append(copy.deepcopy(b))
                                    continue
                                bsteps, blocs, prov = got
                                entry = {"steps": bsteps, "_ref": b.get("ref")}
                                for k in ("note", "when"):
                                    if k in b:
                                        entry[k] = copy.deepcopy(b[k])
                                nb.append(entry)
                                self.count += len(bsteps)
                                self.provenance.append(prov)
                                for rel, l2 in blocs.items():
                                    if rel:
                                        locs["[%d].branches[%d].steps%s" % (len(out), j, rel)] = l2
                            elif isinstance(b.get("steps"), list):
                                walked, wl = self.walk_seq(b["steps"], b_old + ".steps", "", stack, site_loc)
                                entry = copy.deepcopy(b)
                                entry["steps"] = walked
                                nb.append(entry)
                                for rel, l2 in wl.items():
                                    if rel:
                                        locs["[%d].branches[%d].steps%s" % (len(out), j, rel)] = l2
                            else:
                                nb.append(copy.deepcopy(b))
                        cp["branches"] = nb
                out.append(cp)
                if self.count > self.max_steps:
                    self.errors.append(_err(
                        "call_expansion_too_large",
                        "call 展开后步骤总数超过上限 %d" % self.max_steps, old_p))
                continue
            # surviving original step: copy + recurse into containers.
            new_p = "%s[%d]" % (new_prefix, len(out))
            cp = copy.deepcopy(step)
            loc = self._loc(old_p, site_loc)
            if loc:
                locs["[%d]" % len(out)] = loc
            self.count += 1
            for key, seq in _iter_child_seqs(step):
                child_old = "%s.%s" % (old_p, key)
                child_new = "%s.%s" % (new_p, key)
                if key == "body":
                    nb, nl = self.walk_seq(seq, child_old, child_new, stack, site_loc)
                    if nb:
                        cp["body"] = nb[0]
                elif key == "branches":
                    nb, nl = self.walk_seq(seq, child_old, child_new, stack, site_loc)
                    cp["branches"] = nb
                elif key.startswith("cases["):
                    nb, nl = self.walk_seq(seq, child_old, child_new, stack, site_loc)
                    ci = int(re.match(r"^cases\[(\d+)\]", key).group(1))
                    cp["cases"][ci]["steps"] = nb
                else:
                    nb, nl = self.walk_seq(seq, child_old, child_new, stack, site_loc)
                    cp[key] = nb
                for rel, l2 in nl.items():
                    if key == "body":
                        # try body is a single step: "[0]" is the body itself.
                        rel2 = rel[3:] if rel.startswith("[0]") else rel
                        locs["[%d].body%s" % (len(out), rel2)] = l2
                    else:
                        locs["[%d].%s%s" % (len(out), key, rel)] = l2
                if loc:
                    locs["[%d].%s" % (len(out), key)] = loc
            out.append(cp)
            if self.count > self.max_steps:
                self.errors.append(_err(
                    "call_expansion_too_large",
                    "call 展开后步骤总数超过上限 %d" % self.max_steps, old_p));
        return out, locs


def expand_calls(doc, resolver=None, line_map=None,
                 max_depth=MAX_DEPTH_DEFAULT, max_steps=MAX_STEPS_DEFAULT):
    """Inline call nodes (reference, not copy).  Returns
    {ok, doc, errors, provenance, line_map, expanded}.  defs stay in the doc
    (template assets); only executed call sites are inlined.
    """
    out = {"ok": True, "doc": doc, "errors": [], "provenance": [],
           "line_map": line_map, "expanded": False}
    if not isinstance(doc, dict):
        return out
    steps = doc.get("steps")
    if not has_calls(steps):
        return out
    ex = _Expander(doc, resolver, line_map, max_depth, max_steps)
    new_steps, locs = ex.walk_seq(steps, "steps", "steps", [])
    if ex.errors:
        out["ok"] = False
        out["errors"] = ex.errors
        return out
    new_doc = copy.deepcopy(doc)
    new_doc["steps"] = new_steps
    new_map = {}
    if isinstance(line_map, dict):
        for k, v in line_map.items():
            if str(k).startswith("defs.") or k in ("steps", "meta"):
                new_map[k] = v
            elif not str(k).startswith("steps"):
                new_map[k] = v
    for rel, loc in locs.items():
        new_map["steps" + rel] = loc
    if "steps" not in new_map and isinstance(line_map, dict) and "steps" in line_map:
        new_map["steps"] = line_map["steps"]
    out.update({"doc": new_doc, "provenance": ex.provenance,
                "line_map": new_map, "expanded": True})
    return out
