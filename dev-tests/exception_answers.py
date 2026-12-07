"""
Answers built from an exception's text (finding U-006, Documentation/adr/0050-error-answers.md §2.5): the rule the
development tests apply to the resolver, the official data entry API and the portal's routes.

A finding is a return, an abort() or a raise inside an except block whose value uses the exception's text: the name
the handler binds ("except ... as e"), any name assigned from it inside the block (msg = str(e)), or what
traceback.format_exc(), format_exception(), format_exception_only() or sys.exc_info() give, which an unnamed handler
can use as well. The exception's class name (type(e).__name__) and its own code (e.code) are not its text. A line
marked '# own message' (on it or just above) answers a refusal whose text the service's own code wrote; '# log only'
passes the exception to a function that only logs it.

  findings(folder, routes_only=False) -> ["file.py:line", ...]

With routes_only, only except blocks inside functions that answer a route (a decorator ending in get, post, put,
delete, patch, route or errorhandler) are read: the portal's other functions return values, not answers.
"""
import ast
import glob
import os
import re

TRACEBACK_CALLS = {"format_exc", "format_exception", "format_exception_only", "exc_info"}
NOT_TEXT = {"__name__", "code"}            # type(e).__name__, e.code
MARKED = re.compile(r"# (own message|log only)")
ROUTE_DECORATORS = {"get", "post", "put", "delete", "patch", "route", "errorhandler"}


def uses_exception(node: ast.AST, names: set[str]) -> bool:
    """Whether an expression uses one of these names or a traceback call, outside type(e).__name__ and e.code."""
    skipped = set()
    for item in ast.walk(node):
        if isinstance(item, ast.Attribute) and item.attr in NOT_TEXT:
            skipped.update(id(part) for part in ast.walk(item))
    for item in ast.walk(node):
        if id(item) in skipped:
            continue
        if isinstance(item, ast.Name) and item.id in names:
            return True
        if isinstance(item, ast.Call) and getattr(item.func, "attr", getattr(item.func, "id", "")) in TRACEBACK_CALLS:
            return True
    return False


def _answer(node: ast.AST) -> ast.AST | None:
    """The value a node answers with: a return's value, an abort() call, a raise's exception."""
    if isinstance(node, ast.Return):
        return node.value
    if isinstance(node, ast.Raise):
        return node.exc
    if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "abort":
        return node
    return None


def _tainted(handler: ast.ExceptHandler) -> set[str]:
    """The handler's name and every name assigned, inside the block, from something that uses the exception."""
    names = {handler.name} if handler.name else set()
    grew = True
    while grew:
        grew = False
        for node in ast.walk(handler):
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and node.value is not None \
                    and uses_exception(node.value, names):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    for part in ast.walk(target):
                        if isinstance(part, ast.Name) and part.id not in names:
                            names.add(part.id)
                            grew = True
    return names


def _routes(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                isinstance(d, ast.Call) and getattr(d.func, "attr", getattr(d.func, "id", "")) in ROUTE_DECORATORS
                for d in node.decorator_list):
            yield node


def findings(folder: str, routes_only: bool = False) -> list[str]:
    found = []
    for path in sorted(glob.glob(os.path.join(folder, "*.py"))):
        with open(path, encoding="utf-8") as fh:
            source = fh.read()
        tree, lines = ast.parse(source), [""] + source.splitlines()
        scopes = list(_routes(tree)) if routes_only else [tree]
        seen = set()
        for scope in scopes:
            for handler in ast.walk(scope):
                if not isinstance(handler, ast.ExceptHandler) or id(handler) in seen:
                    continue
                seen.add(id(handler))
                names = _tainted(handler)
                for node in ast.walk(handler):
                    value = _answer(node)
                    if value is not None and uses_exception(value, names) \
                            and not (isinstance(node, ast.Raise) and isinstance(value, ast.Name) and value.id in names) \
                            and not MARKED.search(lines[node.lineno] + lines[node.lineno - 1]):
                        found.append(f"{os.path.basename(path)}:{node.lineno}")
    return found
