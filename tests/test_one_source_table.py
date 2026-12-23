"""One source for the table reader, and no function that is written twice."""

import ast

import one_source

RUNTIME = "medical_redactor_onnx/tableformer_runtime.py"
MIN_STATEMENTS = 5


def _functions(module: ast.Module):
    for node in ast.walk(module):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _tag_decoders(sources):
    """(place, name) of each function that names both span tags of the decode loop."""
    for place, module in sources:
        for function in _functions(module):
            words = {n.value for n in ast.walk(function) if isinstance(n, ast.Constant)}
            if {"xcel", "lcel"} <= words:
                yield f"{place}:{function.lineno}", function.name


class _Neutral(ast.NodeTransformer):
    """Give local names a number, so that a copy with renamed variables is still found."""

    def __init__(self, function):
        self._local = {n.arg for n in ast.walk(function) if isinstance(n, ast.arg)} | {
            n.id
            for n in ast.walk(function)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
        }
        self._numbers = {}

    def _number(self, name):
        if name not in self._local:
            return name
        return self._numbers.setdefault(name, f"v{len(self._numbers)}")

    def visit_Name(self, node):
        return ast.Name(self._number(node.id), node.ctx)

    def visit_arg(self, node):
        return ast.arg(self._number(node.arg), None)

    def visit_AnnAssign(self, node):
        if node.value is None:
            return node
        return self.visit(ast.Assign([node.target], node.value))


def _body_key(function) -> str | None:
    """The body as text without local names, or None for a short function."""
    # A second parse of the text: the transformer must not change the caller's tree.
    function = ast.parse(ast.unparse(function)).body[0]
    if ast.get_docstring(function) is not None:
        function.body = function.body[1:]
    count = sum(isinstance(n, ast.stmt) for part in function.body for n in ast.walk(part))
    if count < MIN_STATEMENTS:
        return None
    neutral = _Neutral(function)
    neutral.visit(function.args)
    return "\n".join(ast.dump(neutral.visit(part)) for part in function.body)


def _written_twice(sources) -> list[str]:
    seen, problems = {}, []
    for place, module in sources:
        for function in _functions(module):
            key = _body_key(function)
            if key is None:
                continue
            here = f"{place}:{function.lineno} {function.name}"
            if key in seen:
                problems.append(f"{here} has the same body as {seen[key]}")
            else:
                seen[key] = here
    return problems


def _app_sources():
    # app_files() holds onnx-tableformer/ too.
    return [
        (str(path.relative_to(one_source.ROOT)), one_source.tree(path))
        for path in one_source.app_files()
    ]


def test_one_function_decodes_the_table_tags():
    """Covers: C1"""
    found = list(_tag_decoders(_app_sources()))
    assert any(place.startswith(RUNTIME) for place, _ in found), "the guard lost its target"
    problems = [f"{place} {name}" for place, name in found if not place.startswith(RUNTIME)]
    one_source.report(problems, f"OrtTableFormer.predict in {RUNTIME}")
    assert len(found) == 1, found


def test_parity_check_runs_the_shipped_runtime():
    """Covers: C1"""
    path = one_source.ROOT / "onnx-tableformer" / "test_parity.py"
    modules = {
        node.module
        for node in ast.walk(one_source.tree(path))
        if isinstance(node, ast.ImportFrom)
        and any(alias.name == "OrtTableFormer" for alias in node.names)
    }
    problems = [] if modules == {RUNTIME[:-3].replace("/", ".")} else [f"{path.name}: {modules}"]
    one_source.report(problems, f"OrtTableFormer from {RUNTIME}")


def test_table_model_files_and_step_limit_have_no_second_value():
    """Covers: C2"""
    path = one_source.ROOT / RUNTIME
    problems = [
        f"{one_source.where(path, line)} {text}"
        for line, text in one_source.strings(path)
        if text.endswith(".onnx.data") or text == "tm_config.json"
    ]
    one_source.report(problems, "TABLEFORMER_REQUIRED_FILES in medical_redactor_onnx/paths.py")
    init = next(f for f in _functions(one_source.tree(path)) if f.name == "__init__")
    problems = [one_source.where(path, init.lineno)] if init.args.defaults else []
    one_source.report(problems, "predict.max_steps in tm_config.json, passed by the predictor")


def test_no_function_is_written_twice():
    """Covers: C1"""
    one_source.report(
        _written_twice(_app_sources()), "one shared function that both places import"
    )


def test_the_copy_guards_find_a_copy():
    """The guards must see a copy, also when its variables have other names."""
    source = one_source.read(RUNTIME)
    copy = source.replace("bbox1", "first").replace("output_tags", "result")
    sources = [("shipped.py", ast.parse(source)), ("copy.py", ast.parse(copy))]

    assert len(list(_tag_decoders(sources))) == 2
    problems = _written_twice(sources)
    assert any("copy.py" in p and "shipped.py" in p and " predict " in p for p in problems)
