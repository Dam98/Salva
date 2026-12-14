"""Controlli statici e di regressione sullo script PC-DMIS BASIC (Cypress Enable).

Non c'è PC-DMIS nei test: si verifica lo script contro la documentazione Hexagon del linguaggio
(elenco ufficiale di funzioni/istruzioni/parole riservate, tipi ammessi nei parametri delle Sub)
e dell'automazione (costanti usate), più simulazione della sequenza COM e test di stress.
"""
import re
from pathlib import Path

import pytest

from alinea.pcdmis_basic import MAX_CALLS_PER_BLOCK, build_basic
from alinea.pipeline import analyze, make_program

EX = Path(__file__).resolve().parent.parent / "esempi"

# "Functions, Statements, Reserved words - Quick Reference" (PC-DMIS BASIC, Hexagon)
RESERVED = set("""Abs Access Alias And Any App AppActivate Asc Atn As Base Beep Begin Binary ByVal Call Case ChDir
ChDrive Choose Chr Const Cos CurDir CDbl CInt CLng CSng CStr CVar CVDate Close CreateObject Date Day Declare Dim
Dir Do Loop Dialog DDEInitiate DDEExecute DateSerial DateValue Double Else ElseIf End EndIf EOF Eqv Erase Err
Error Exit Exp Explicit False FileCopy FileLen Fix For Next Format Function Get GetAttr GoTo Global GetObject Hex
Hour If Then Imp Input InputBox InStr Int Integer Is IsEmpty IsNull IsNumeric IsDate Kill LBound LCase Left Len
Let LOF Log Long LTrim Line Mid Minute MkDir Mod Month MsgBox Name Not Now Oct On Open OKButton Object Option
Optional Or Print Private Put Randomize Rem ReDim RmDir Rnd Return Rtrim Seek SendKeys Set SetAttr Second Select
Shell Sin Sqr Stop Str Sng Single Space Static Step String Sub StringComp Tan Text TextBox Time Timer TimeSerial
TimeValue Then Type Trim True To UBound UCase Until Val Variant VarType Write While Weekday Wend With Xor Year
Boolean Byte Currency""".split())
RESERVED_UP = {w.upper() for w in RESERVED}
EXTRA_FORBIDDEN_NAMES = {"APPEND", "OUTPUT", "BYREF", "NOTHING", "NEW", "PUBLIC"}

# Tipi di parametro documentati in Hexagon "Sub Statement"
SUB_PARAM_TYPES = {"String", "Integer", "Double", "Long", "Variant"}

# costanti dell'automazione PC-DMIS usate dallo script, verificate sulla documentazione Hexagon
# (OBTYPE, ENUM_FIELD_TYPES, FPOINT_TYPES, FVECTOR_TYPES, FDATA_DATASET, FHITDATA_TYPES, UNITTYPE, PCD_*)
DOCUMENTED = {
    "SET_COMMENT", "MAN_DCC_MODE", "SET_ACTIVE_TIP", "MOVE_POINT", "AUTO_CIRCLE", "AUTO_CYLINDER", "AUTO_PLANE",
    "AUTO_LINE", "AUTO_VECTOR_FEATURE", "CONST_BF_LINE", "START_ALIGN", "LEVEL_ALIGN", "ROTATE_ALIGN",
    "TRANS_ALIGN", "END_ALIGN", "DIMENSION_START_LOCATION", "DIMENSION_D_LOCATION", "DIMENSION_END_LOCATION",
    "DIMENSION_TRUE_START_POSITION", "DIMENSION_TRUE_X_LOCATION", "DIMENSION_TRUE_Y_LOCATION",
    "DIMENSION_TRUE_Z_LOCATION", "DIMENSION_TRUE_DF_LOCATION", "DIMENSION_TRUE_DIAM_LOCATION",
    "DIMENSION_TRUE_END_POSITION", "DIMENSION_3D_DISTANCE", "DIMENSION_FLATNESS", "DIMENSION_CYLINDRICITY",
    "DIMENSION_ROUNDNESS", "DIMENSION_PERPENDICULARITY", "DIMENSION_PARALLELISM",
    "NORM_RELEARN", "THEO_X", "THEO_Y", "THEO_Z", "ID", "REF_ID", "AXIS",
    "FPOINT_CENTROID", "FPOINT_STARTPOINT", "FPOINT_ENDPOINT", "FDATA_THEO", "FDATA_TARG",
    "FVECTOR_VECTOR", "FVECTOR_ANGLE_VECTOR", "FVECTOR_SURFACE_VECTOR", "FHITDATA_CENTROID", "FHITDATA_VECTOR",
    "PCD_XPLUS", "PCD_XMINUS", "PCD_YPLUS", "PCD_YMINUS", "PCD_ZPLUS", "PCD_ZMINUS", "MM",
}


@pytest.fixture(scope="module")
def script():
    r = analyze(str(EX / "supporto.stp"), str(EX / "supporto_disegno.pdf"), {}, log=lambda m: None)
    return make_program(r["_fs"], r["plan"], {"part_name": "SUP-2040", "probe": "PROBE1"})["basic"]


@pytest.fixture(scope="module")
def staffa_script():
    r = analyze(str(EX / "staffa.stp"), str(EX / "staffa_disegno.pdf"), {}, log=lambda m: None)
    return make_program(r["_fs"], r["plan"], {"part_name": "STAFFA", "probe": "PROBE1"})["basic"]


def _strip_comment(ln: str) -> str:
    in_s = False
    for i, ch in enumerate(ln):
        if ch == '"':
            in_s = not in_s
        elif ch == "'" and not in_s:
            return ln[:i]
    return ln


def _code(script: str) -> list[str]:
    """Righe di codice senza commenti né stringhe (le stringhe diventano "")."""
    return [re.sub(r'"(?:""|[^"])*"', '""', _strip_comment(ln)) for ln in script.split("\r\n")]


def _split_args(arg_text: str) -> list[str]:
    out, cur, in_s, depth = [], [], False, 0
    i = 0
    while i < len(arg_text):
        ch = arg_text[i]
        if ch == '"':
            if in_s and i + 1 < len(arg_text) and arg_text[i + 1] == '"':
                cur.append('""')
                i += 2
                continue
            in_s = not in_s
        elif not in_s:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                out.append("".join(cur).strip())
                cur = []
                i += 1
                continue
        cur.append(ch)
        i += 1
    if cur or out:
        out.append("".join(cur).strip())
    return [a for a in out if a != ""]


def _parse_subs(script: str) -> tuple[list[str], dict[str, dict]]:
    """Restituisce (dichiarazioni a livello di modulo, mappa ordinata nome Sub -> metadati)."""
    module_lines: list[str] = []
    subs: dict[str, dict] = {}
    cur_name: str | None = None
    for idx, ln in enumerate(_code(script), 1):
        s = ln.strip()
        m = re.match(r"^Sub\s+(\w+)(?:\((.*)\))?\s*$", s)
        if m:
            assert cur_name is None, f"Sub annidata alla riga {idx}: {ln}"
            name = m.group(1)
            assert name not in subs, f"Sub duplicata: {name}"
            params: list[tuple[str, str]] = []
            if m.group(2) is not None and m.group(2).strip():
                for p in m.group(2).split(","):
                    pm = re.match(r"^\s*(?:ByVal\s+)?(\w+)\s+As\s+(\w+)\s*$", p)
                    assert pm, f"parametro non valido in {name}: {p}"
                    params.append((pm.group(1), pm.group(2)))
            cur_name = name
            subs[name] = {"params": params, "body": [], "start": idx, "order": len(subs)}
        elif re.match(r"^End Sub\s*$", s):
            assert cur_name is not None, f"End Sub senza Sub alla riga {idx}"
            subs[cur_name]["end"] = idx
            cur_name = None
        elif cur_name is not None:
            subs[cur_name]["body"].append(ln)
        else:
            module_lines.append(ln)
    assert cur_name is None, f"Sub non chiusa: {cur_name}"
    return module_lines, subs


def _assert_cypress_valid(script: str) -> None:
    """Verifica tutte le regole statiche di compatibilità Cypress Enable / Hexagon."""
    assert "\r\n" in script and "\n" not in script.replace("\r\n", "")
    for ln in script.split("\r\n"):
        assert _strip_comment(ln).count('"') % 2 == 0, ln

    code = _code(script)
    module_lines, subs = _parse_subs(script)
    assert "Main" in subs

    # Nomi Sub e parametri validi (max 40 car., nessun conflitto, tipi documentati)
    for name, info in subs.items():
        assert len(name) <= 40 and re.match(r"^[A-Za-z]\w*$", name), name
        assert name.upper() not in RESERVED_UP | DOCUMENTED | EXTRA_FORBIDDEN_NAMES, name
        for pname, ptype in info["params"]:
            assert len(pname) <= 40 and re.match(r"^[A-Za-z]\w*$", pname), pname
            assert pname.upper() not in RESERVED_UP | DOCUMENTED | EXTRA_FORBIDDEN_NAMES, (name, pname)
            assert ptype in SUB_PARAM_TYPES, f"{name}: tipo parametro non documentato {ptype}"

    # Niente etichette, GoTo/Gosub, Resume non consentiti o continuazioni di riga
    for ln in code:
        assert not re.match(r"\s*\w+:\s*$", ln), f"etichetta: {ln}"
        assert not re.search(r"\b(GoTo|Gosub)\b", ln.replace("On Error Resume Next", ""), re.I), ln
        assert "Resume" not in ln.replace("On Error Resume Next", ""), ln
        assert " _" not in ln.rstrip()[-2:], "continuazione di riga non necessaria"

    # Niente builtin non documentate
    joined = "\n".join(code)
    for bad in ("Error$", "IIf(", "CStr(", "Nothing"):
        assert bad not in joined, bad
    sub_names = set(subs)
    for ln in code:
        stripped = ln.strip()
        if re.match(r"^Sub\s+\w+\s*\(", stripped):
            continue
        # rimuove la testa "Call SubName(" per controllare solo funzioni/builtin negli argomenti
        check_ln = re.sub(r"\bCall\s+([A-Za-z]\w*)\s*\(", "(", stripped)
        for fn in re.findall(r"(?<![\w.])([A-Za-z]\w*)\s*\(", check_ln):
            assert fn in RESERVED or fn.upper() in RESERVED_UP, f"funzione non documentata: {fn} in {ln}"

    # Ogni Call punta a una Sub definita PRIMA del chiamante con esatto numero di argomenti
    for caller, info in subs.items():
        for ln in info["body"]:
            for m in re.finditer(r"\bCall\s+(\w+)(?:\((.*)\))?", ln):
                callee = m.group(1)
                assert callee in sub_names, f"{caller}: Sub sconosciuta {callee}"
                assert subs[callee]["order"] < info["order"], f"{caller} chiama {callee} definita dopo"
                raw_args = m.group(2)
                nargs = len(_split_args(raw_args)) if raw_args is not None else 0
                expected = len(subs[callee]["params"])
                assert nargs == expected, f"{caller} -> {callee}: attesi {expected} arg, trovati {nargs} in {ln}"

    # Blocchi If/For bilanciati
    block_if = sum(1 for ln in code if re.match(r"\s*If .* Then\s*$", ln))
    assert block_if == sum(1 for ln in code if re.match(r"\s*End If\s*$", ln))
    assert sum(1 for ln in code if re.match(r"\s*For \w+ = ", ln)) == sum(1 for ln in code if re.match(r"\s*Next\b", ln))

    # Variabili dichiarate (modulo o locali), nessun conflitto, parametri mai riassegnati
    mod_decl = {m.group(1).upper() for ln in module_lines for m in [re.match(r"\s*Dim (\w+) As \w+", ln)] if m}
    assert mod_decl
    assert not (mod_decl & (RESERVED_UP | DOCUMENTED | EXTRA_FORBIDDEN_NAMES)), mod_decl
    for name, info in subs.items():
        loc_decl = {m.group(1).upper() for ln in info["body"] for m in [re.match(r"\s*Dim (\w+) As \w+", ln)] if m}
        assert not (loc_decl & (RESERVED_UP | DOCUMENTED | EXTRA_FORBIDDEN_NAMES)), (name, loc_decl)
        param_names = {p.upper() for p, _ in info["params"]}
        allowed = mod_decl | loc_decl
        for ln in info["body"]:
            m = re.match(r"\s*(?:Set\s+|For\s+)?(\w+)\s*=", ln)
            if m and m.group(1).upper() not in ("IF",):
                var = m.group(1).upper()
                assert var not in param_names, f"{name}: parametro modificato: {ln}"
                assert var in allowed, f"{name}: variabile non dichiarata: {ln}"

    # Costanti PC-DMIS tutte documentate
    used = set()
    for ln in code:
        used |= set(re.findall(r"(?<![\w.])([A-Z][A-Z0-9_]+)\b", ln))
    unknown = {u for u in used if ("_" in u or u in ("ID", "AXIS", "MM"))} - DOCUMENTED - RESERVED_UP
    assert not unknown, unknown

    # Niente virgole decimali negli argomenti numerici
    for name, info in subs.items():
        if name.startswith("Blocco"):
            body = "\n".join(info["body"])
            assert not re.search(r"\d,\d{4}\b", body.replace(", ", ";"))


def _run_basic(script: str, fail_on: set[str] | None = None,
               mode_field: int = 12) -> tuple[list[tuple], dict[str, list[str]]]:
    """Esecutore minimale del sottoinsieme BASIC generato per verificare sequenza COM e log."""
    fail_on = set(fail_on or ())
    mode_texts = {1: "MANUAL", 2: "DCC"}
    level_texts = {1: "XPLUS", 2: "YPLUS", 3: "ZPLUS"}
    lines = script.split("\r\n")
    subs: dict[str, tuple[list[tuple[str, str]], list[str]]] = {}
    cur_name: str | None = None
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("'"):
            continue
        m = re.match(r"^Sub\s+(\w+)(?:\((.*)\))?$", s)
        if m:
            params: list[tuple[str, str]] = []
            if m.group(2):
                for p in m.group(2).split(","):
                    pm = re.match(r"^\s*(?:ByVal\s+)?(\w+)\s+As\s+(\w+)\s*$", p)
                    assert pm
                    params.append((pm.group(1), pm.group(2)))
            cur_name = m.group(1)
            subs[cur_name] = (params, [])
        elif s == "End Sub":
            cur_name = None
        elif cur_name is not None:
            subs[cur_name][1].append(s)

    trace: list[tuple] = []
    files: dict[str, list[str]] = {}
    open_files: dict[str, str] = {}
    gvars: dict[str, object] = {}
    err = {"Number": 0, "Description": ""}

    def lookup(name: str, lvars: dict):
        if name in lvars:
            return lvars[name]
        if name in gvars:
            return gvars[name]
        return name

    def eval_expr(expr: str, lvars: dict):
        expr = expr.strip()
        parts, cur_p, in_s, depth, i = [], [], False, 0, 0
        while i < len(expr):
            ch = expr[i]
            if ch == '"':
                if in_s and i + 1 < len(expr) and expr[i + 1] == '"':
                    cur_p.append('""')
                    i += 2
                    continue
                in_s = not in_s
            elif not in_s:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                elif ch == "&" and depth == 0:
                    parts.append("".join(cur_p).strip())
                    cur_p = []
                    i += 1
                    continue
            cur_p.append(ch)
            i += 1
        parts.append("".join(cur_p).strip())
        if len(parts) > 1:
            return "".join(str(eval_expr(p, lvars)) for p in parts)
        if expr.startswith('"') and expr.endswith('"'):
            return expr[1:-1].replace('""', '"')
        if expr == "True":
            return True
        if expr == "False":
            return False
        if expr == "CurDir":
            return "C:\\WORK"
        if expr == "Err.Number":
            return err["Number"]
        if expr == "Err.Description":
            return err["Description"]
        if re.match(r"^-?\d+\.\d+$", expr):
            return float(expr)
        if re.match(r"^-?\d+$", expr):
            return int(expr)
        m = re.match(r"^(\w+)\s*\+\s*(\d+)$", expr)
        if m:
            return lookup(m.group(1), lvars) + int(m.group(2))
        m = re.match(r"^(\w+)\((.*)\)$", expr)
        if m:
            fn, arg_s = m.group(1), m.group(2)
            args = [eval_expr(a, lvars) for a in _split_args(arg_s)]
            if fn == "Chr":
                return chr(args[0])
            if fn == "Len":
                return len(str(args[0]))
            if fn == "Left":
                return str(args[0])[:args[1]]
            if fn == "UCase":
                return str(args[0]).upper()
            if fn == "InStr":
                idx = str(args[0]).find(str(args[1]))
                return idx + 1 if idx >= 0 else 0
            if fn == "CreateObject":
                trace.append(("CreateObject", args[0]))
                return "DMIS_APP"
            if fn == "InputBox":
                trace.append(("InputBox", args[0], args[1], args[2]))
                return args[2]
            if fn == "MsgBox":
                trace.append(("MsgBox", args[0], args[1], args[2]))
                return 7
        m = re.match(r"^([\w.]+)\((.*)\)$", expr)
        if m:
            meth, arg_s = m.group(1), m.group(2)
            args = [eval_expr(a, lvars) for a in _split_args(arg_s)]
            if meth == "DmisApp.PartPrograms.Add":
                trace.append(("PartPrograms.Add", tuple(args)))
                return "DMIS_PART"
            if meth == "DmisCommands.Add":
                trace.append(("Commands.Add", args[0], args[1]))
                if args[0] in fail_on:
                    err["Number"], err["Description"] = 100, f"fail {args[0]}"
                return {"type": args[0], "text": {}, "toggle": 1}
            if meth == "DmisCommand.GetText":
                cmd = lookup("DmisCommand", lvars)
                field = args[0]
                if cmd["type"] == "MAN_DCC_MODE":
                    return mode_texts.get(cmd["toggle"], "") if field == mode_field else ""
                if cmd["type"] == "LEVEL_ALIGN" and field == "AXIS":
                    return cmd["text"].get("AXIS") or level_texts.get(cmd["toggle"], "")
                return cmd["text"].get(field, "")
            if meth == "DmisCommand.SetToggleString":
                cmd = lookup("DmisCommand", lvars)
                cmd["toggle"] = args[0]
                if cmd["type"] == "LEVEL_ALIGN":
                    cmd["text"]["AXIS"] = level_texts.get(args[0], "")
                if cmd["type"] not in ("MAN_DCC_MODE", "LEVEL_ALIGN"):
                    trace.append(("SetToggleString", tuple(args)))
                return True
            if meth == "DmisCommand.PutText":
                cmd = lookup("DmisCommand", lvars)
                if cmd["type"] == "LEVEL_ALIGN" and args[1] == "AXIS" and "LEVEL_PUTTEXT_IGNORE" in fail_on:
                    cmd["text"][args[1]] = "WRONG"
                else:
                    cmd["text"][args[1]] = args[0]
                trace.append(("PutText", tuple(args)))
                return True
            if meth.startswith("DmisFeat."):
                op = meth.split(".")[1]
                if op in fail_on:
                    err["Number"], err["Description"] = 100, f"fail {op}"
                trace.append(("Feat." + op, tuple(args)))
                return True
        if expr == "DmisPart.Commands":
            return "DMIS_CMDS"
        if expr == "DmisCommand.FeatureCommand":
            return "DMIS_FEAT"
        return lookup(expr, lvars)

    def eval_cond(cond: str, lvars: dict) -> bool:
        cond = cond.strip()
        if " Or " in cond:
            return any(eval_cond(p, lvars) for p in cond.split(" Or "))
        if " And " in cond:
            return all(eval_cond(p, lvars) for p in cond.split(" And "))
        if cond.startswith("Not "):
            return not eval_cond(cond[4:], lvars)
        for op in ("<>", "=", "<", ">"):
            if f" {op} " in cond:
                a, b = cond.split(f" {op} ", 1)
                va, vb = eval_expr(a, lvars), eval_expr(b, lvars)
                return {"<>": va != vb, "=": va == vb, "<": va < vb, ">": va > vb}[op]
        return bool(eval_expr(cond, lvars))

    def exec_sub(name: str, arg_vals: list):
        params, body = subs[name]
        lvars: dict[str, object] = {}
        for (pn, pt), v in zip(params, arg_vals):
            if pt == "Double":
                v = float(v)
            elif pt in ("Long", "Integer") and isinstance(v, (int, float)):
                v = int(v)
            lvars[pn] = v

        def run_block(stmts: list[str]):
            i = 0
            while i < len(stmts):
                st = stmts[i]
                if st.startswith("Dim "):
                    m = re.match(r"^Dim\s+(\w+)\s+As\s+(\w+)$", st)
                    lvars[m.group(1)] = "" if m.group(2) == "String" else (False if m.group(2) == "Boolean" else 0)
                elif st == "On Error Resume Next":
                    pass
                elif st == "Err.Clear":
                    err["Number"], err["Description"] = 0, ""
                elif st == "Exit Sub":
                    return "EXIT_SUB"
                elif st == "Exit For":
                    return "EXIT_FOR"
                elif st.startswith("Call "):
                    m = re.match(r"^Call\s+(\w+)(?:\((.*)\))?$", st)
                    cargs = [eval_expr(a, lvars) for a in _split_args(m.group(2))] if m.group(2) is not None else []
                    exec_sub(m.group(1), cargs)
                elif st.startswith("If ") and not st.endswith(" Then"):
                    m = re.match(r"^If\s+(.*?)\s+Then\s+(.*)$", st)
                    if eval_cond(m.group(1), lvars):
                        res = run_block([m.group(2)])
                        if res:
                            return res
                elif st.startswith("If ") and st.endswith(" Then"):
                    cond = st[3:-5]
                    depth, j, else_idx = 1, i + 1, None
                    while depth > 0:
                        if stmts[j].startswith("If ") and stmts[j].endswith(" Then"):
                            depth += 1
                        elif stmts[j] == "End If":
                            depth -= 1
                        elif stmts[j] == "Else" and depth == 1:
                            else_idx = j
                        j += 1
                    end_idx = j - 1
                    if eval_cond(cond, lvars):
                        res = run_block(stmts[i + 1:else_idx if else_idx else end_idx])
                    elif else_idx is not None:
                        res = run_block(stmts[else_idx + 1:end_idx])
                    else:
                        res = None
                    if res:
                        return res
                    i = end_idx
                elif st.startswith("For "):
                    m = re.match(r"^For\s+(\w+)\s*=\s*(\d+)\s+To\s+(\d+)$", st)
                    var, a, b = m.group(1), int(m.group(2)), int(m.group(3))
                    depth, j = 1, i + 1
                    while depth > 0:
                        if stmts[j].startswith("For "):
                            depth += 1
                        elif stmts[j].startswith("Next"):
                            depth -= 1
                        j += 1
                    end_idx = j - 1
                    for val in range(a, b + 1):
                        (lvars if var in lvars else gvars)[var] = val
                        res = run_block(stmts[i + 1:end_idx])
                        if res == "EXIT_FOR":
                            break
                        if res == "EXIT_SUB":
                            return "EXIT_SUB"
                    i = end_idx
                elif st.startswith("Open "):
                    m = re.match(r"^Open\s+(.*?)\s+For\s+(Output|Append)\s+As\s+#(\d+)$", st)
                    path = eval_expr(m.group(1), lvars)
                    if m.group(2) == "Output":
                        files[path] = []
                    else:
                        files.setdefault(path, [])
                    open_files[m.group(3)] = path
                elif st.startswith("Print #"):
                    m = re.match(r"^Print\s+#(\d+),\s*(.*)$", st)
                    files[open_files[m.group(1)]].append(str(eval_expr(m.group(2), lvars)))
                elif st.startswith("Close #"):
                    open_files.pop(st.split("#")[1].strip(), None)
                elif st.startswith("MsgBox "):
                    trace.append(("MsgBox", tuple(eval_expr(a, lvars) for a in _split_args(st[7:]))))
                elif st == "DmisPart.RefreshPart":
                    trace.append(("RefreshPart",))
                elif st == "DmisPart.Save":
                    trace.append(("Save",))
                    if "Save" in fail_on:
                        err["Number"], err["Description"] = 100, "save fail"
                elif st.startswith("DmisPart.SaveAs "):
                    trace.append(("SaveAs", eval_expr(st[16:], lvars)))
                    if "SaveAs" in fail_on:
                        err["Number"], err["Description"] = 100, "saveas fail"
                elif st.startswith("DmisCommand.CommentCommand.AddLine "):
                    trace.append(("Comment.AddLine", eval_expr(st[35:], lvars)))
                elif st.startswith("Set "):
                    lhs, rhs = st[4:].split("=", 1)
                    lhs = lhs.strip()
                    val = eval_expr(rhs, lvars)
                    (lvars if lhs in lvars else gvars)[lhs] = val
                elif "=" in st:
                    lhs, rhs = st.split("=", 1)
                    lhs = lhs.strip()
                    val = eval_expr(rhs, lvars)
                    if "." in lhs:
                        trace.append(("Prop", lhs, val))
                    else:
                        (lvars if lhs in lvars else gvars)[lhs] = val
                else:
                    raise AssertionError(f"istruzione non gestita: {st}")
                i += 1
            return None

        run_block(body)

    for ln in lines:
        m = re.match(r"^Dim\s+(\w+)\s+As\s+(\w+)$", ln)
        if m:
            gvars[m.group(1)] = "" if m.group(2) == "String" else (False if m.group(2) == "Boolean" else 0)
    exec_sub("Main", [])
    return trace, files


def test_examples_cypress_compatibility(script, staffa_script):
    _assert_cypress_valid(script)
    _assert_cypress_valid(staffa_script)
    # Le procedure restano corte e modulari (niente Main monolitico)
    for s in (script, staffa_script):
        _, subs = _parse_subs(s)
        assert any(name.startswith("Blocco") for name in subs)
        for name, info in subs.items():
            assert info["end"] - info["start"] + 1 <= MAX_CALLS_PER_BLOCK + 30, f"{name} troppo lunga"


def test_safe_moves_and_com_execution_on_examples(script, staffa_script):
    for s in (script, staffa_script):
        trace, files = _run_basic(s)
        adds = [ev[1] for ev in trace if ev[0] == "Commands.Add"]
        dcc = next(i for i, a in enumerate(adds) if a == "MAN_DCC_MODE" and i > 10)
        feats = ("AUTO_CIRCLE", "AUTO_CYLINDER", "AUTO_PLANE", "AUTO_LINE", "AUTO_VECTOR_FEATURE")
        for i, a in enumerate(adds):
            if i > dcc and a in feats:
                assert "MOVE_POINT" in adds[max(0, i - 3):i], f"feature {i} senza avvicinamento sicuro"
        assert ("RefreshPart",) in trace and ("Save",) in trace
        log_lines = next(iter(files.values()))
        assert any(ln.startswith("Avvio Blocco 1/") for ln in log_lines)
        assert any(ln.startswith("Avvio Salvataggio") for ln in log_lines)
        assert f"Comandi creati: {len(adds)}   Problemi: 0" in log_lines


def test_all_ops_and_error_diagnostics_and_bounded_memory():
    ops = [
        {"op": "comment", "lines": ["Intestazione", 'Con "virgolette"']},
        {"op": "mode", "mode": "MANUAL"},
        {"op": "safe_path", "points": [[0, 0, 50]]},
        {"op": "plane", "id": "PLN_A", "centroid": [10, 20, 0], "normal": [0, 0, 1],
         "hits": [[1, 2, 0], [3, 4, 0], [5, 6, 0]]},
        {"op": "plane", "id": "PLN_V", "centroid": [0, 0, 10], "normal": [1, 0, 0], "hits": []},
        {"op": "line", "id": "LIN_B", "start": [0, 0, 0], "end": [10, 0, 0], "normal": [0, -1, 0]},
        {"op": "point", "id": "PNT_C", "p": [0, 5, 1], "normal": [-1, 0, 0]},
        {"op": "constr_line", "id": "LIN_BC", "feats": ["CIR_B", "CIR_C"]},
        {"op": "align_start", "id": "A_MAN", "recall": "STARTUP"},
        {"op": "align", "kind": "LEVEL", "axis": "ZPLUS", "feat": "PLN_A"},
        {"op": "align", "kind": "ROTATE", "axis": "XPLUS", "about": "ZPLUS", "feat": "LIN_B"},
        {"op": "align", "kind": "TRANS", "axis": "XAXIS", "feat": "PNT_C"},
        {"op": "align_end"},
        {"op": "mode", "mode": "DCC"},
        {"op": "tip", "tip": "T1A90B-90"},
        {"op": "safe_path", "points": [[10, 10, 50], [10, 10, 5]]},
        {"op": "circle", "id": "CIR_1", "center": [10, 10, 0], "vector": [0, 0, 1], "angle_vec": [1, 0, 0],
         "diam": 12.5, "inner": True, "hits": 4, "depth": 1.5, "cylinder": False, "length": 5.0},
        {"op": "circle", "id": "CYL_1", "center": [20, 10, 0], "vector": [0, 0, 1], "angle_vec": [1, 0, 0],
         "diam": 35.0, "inner": False, "hits": 8, "depth": 2.0, "cylinder": True, "length": 25.0},
        {"op": "dim", "kind": "diameter", "id": "D001", "feat": "CIR_1", "label": "D12.5",
         "nominal": 12.5, "plus": 0.02, "minus": 0.01},
        {"op": "dim", "kind": "position", "id": "D002", "feat": "CIR_1", "label": "TP 0.1",
         "axes": {"X": 10.0, "Y": 10.0}, "diam": 12.5, "tol": 0.1, "modifier": "MMC", "datums": ["A", "B", "C"]},
        {"op": "dim", "kind": "position", "id": "D003", "feat": "CYL_1", "label": "TP 1ax",
         "axes": {"Z": 5.0}, "diam": 35.0, "tol": 0.2, "modifier": "LMC", "datums": []},
        {"op": "dim", "kind": "distance", "id": "D004", "feat": "PLN_A", "ref": "PLN_V", "label": "Dist",
         "nominal": 20.0, "plus": 0.1, "minus": 0.1},
        {"op": "dim", "kind": "flatness", "id": "D005", "feat": "PLN_A", "label": "Flat", "tol": 0.02},
        {"op": "dim", "kind": "perpendicularity", "id": "D006", "feat": "CYL_1", "ref": "PLN_A",
         "label": "Perp", "tol": 0.03},
        {"op": "dim", "kind": "concentricity", "id": "D007", "feat": "CIR_1", "label": "Conc", "tol": 0.05},
    ]
    s = build_basic(ops, "SYNTH", "PROBE1")
    _assert_cypress_valid(s)

    trace, files = _run_basic(s, fail_on={"AUTO_CIRCLE", "SetHit", "LEVEL_PUTTEXT_IGNORE", "Save", "SaveAs"})
    log = next(iter(files.values()))
    assert any("ERRORE [Blocco 1/1]: CIR_1: fail AUTO_CIRCLE" in ln for ln in log)
    assert any("NOTA [Blocco 1/1]: PLN_A: posizione dei punti non impostata" in ln for ln in log)
    assert any("ERRORE [Salvataggio]: Salvataggio: saveas fail" in ln for ln in log)
    assert any("Problemi: 2" in ln for ln in log)
    assert ("SaveAs", "C:\\WORK\\SYNTH.PRG") in trace

    # Con molti errori consecutivi il log su disco li registra tutti mentre il MsgBox resta compatto
    many_ops = [{"op": "circle", "id": f"CIR_{i}", "center": [float(i), 0.0, 0.0], "vector": [0.0, 0.0, 1.0],
                 "angle_vec": [1.0, 0.0, 0.0], "diam": 10.0, "inner": True, "hits": 4, "depth": 2.0,
                 "cylinder": False, "length": 5.0} for i in range(80)]
    s_many = build_basic(many_ops, "ERRTEST", "PROBE1")
    trace_m, files_m = _run_basic(s_many, fail_on={"AUTO_CIRCLE"})
    log_m = next(iter(files_m.values()))
    assert sum(1 for ln in log_m if ln.startswith("ERRORE [Blocco ")) == 80
    final_msg = [ev[1][0] for ev in trace_m if ev[0] == "MsgBox"][-1]
    assert len(final_msg) < 1200


def test_stress_1000_circles_bounded_procedures():
    ops_plain = [
        {"op": "circle", "id": f"CIR_{i}", "center": [float(i), 0.0, 0.0], "vector": [0.0, 0.0, 1.0],
         "diam": 10.0, "inner": True, "hits": 4, "depth": 2.0, "cylinder": False, "length": 5.0,
         "angle_vec": [1.0, 0.0, 0.0]}
        for i in range(1000)
    ]
    s = build_basic(ops_plain, "STRESS", "PROBE1")
    _assert_cypress_valid(s)
    _, subs = _parse_subs(s)
    blocks = [n for n in subs if n.startswith("Blocco")]
    assert len(blocks) >= 16
    for name in blocks:
        assert subs[name]["end"] - subs[name]["start"] + 1 <= MAX_CALLS_PER_BLOCK + 10
    assert subs["Main"]["end"] - subs["Main"]["start"] + 1 < 120
    assert len(s.split("\r\n")) < 2000

    ops_safe = [{"op": "mode", "mode": "DCC"}] + [
        {"op": "safe_path", "points": [[float(i), 0.0, 50.0]]} if j == 0 else ops_plain[i]
        for i in range(1000) for j in (0, 1)
    ]
    s_safe = build_basic(ops_safe, "STRESS_SAFE", "PROBE1")
    _assert_cypress_valid(s_safe)
    _, subs_s = _parse_subs(s_safe)
    for name, info in subs_s.items():
        if name.startswith("Blocco"):
            assert info["end"] - info["start"] + 1 <= MAX_CALLS_PER_BLOCK + 10
    assert subs_s["Main"]["end"] - subs_s["Main"]["start"] + 1 < 150
    assert len(s_safe.split("\r\n")) < 4000


def test_empty_ops():
    s = build_basic([], "VUOTO", "PROBE1")
    _assert_cypress_valid(s)
    trace, files = _run_basic(s)
    assert ("RefreshPart",) in trace and ("Save",) in trace
    log = next(iter(files.values()))
    assert any("Blocchi: 0" in ln for ln in log)
    assert "Comandi creati: 0   Problemi: 0" in log


def test_static_build_includes_every_imported_module():
    import ast
    import importlib.util

    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("build_static", root / "tools" / "build_static.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    included = set(mod.PY_MODULES)
    todo, seen = ["browser"], set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        tree = ast.parse((root / "alinea" / f"{name}.py").read_text(encoding="utf-8"))
        todo += [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level == 1 and n.module]
    assert seen <= included, f"moduli mancanti nella build web: {seen - included}"
