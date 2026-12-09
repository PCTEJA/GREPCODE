"""Conservative one-hop Python source references; no imports are executed."""
import ast
from collections import Counter
from functools import lru_cache
from pathlib import PurePosixPath
from symtable import symtable

from .lines import source_lines

DECLARATIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def module_path(path, statement, sources):
    module = (statement.module or "").split(".") if statement.module else []
    if statement.level:
        package = PurePosixPath(path).parts[:-1]
        if len(package) < statement.level:
            return None
        base = "/".join((*package[:len(package) - statement.level + 1], *module))
        roots = (base,)
    else:
        base = "/".join(module)
        roots = (base, f"src/{base}")
    matches = [candidate for base in roots for candidate in (f"{base}.py", f"{base}/__init__.py")
               if candidate in sources]
    return matches[0] if len(matches) == 1 and matches[0] != path else None


def lookup(table, name):
    try:
        return table.lookup(name)
    except KeyError:
        return None


def import_map(path, tree, symbols, sources):
    # Star imports may alter bindings without naming them explicitly.
    imports = [item for item in ast.walk(tree) if isinstance(item, (ast.Import, ast.ImportFrom))]
    names = Counter(alias.asname or alias.name.split(".")[0] for item in imports for alias in item.names)
    if "*" in names:
        return {}
    result = {}
    for stmt in tree.body:
        if not isinstance(stmt, ast.ImportFrom):
            continue
        target = module_path(path, stmt, sources)
        if target is None:
            continue
        for alias in stmt.names:
            name = alias.asname or alias.name
            symbol = lookup(symbols, name)
            if names[name] == 1 and symbol and symbol.is_imported() and not symbol.is_assigned():
                result[name] = target, alias.name, stmt.lineno
    return result


class Calls(ast.NodeVisitor):
    def __init__(self, begin, end, scope):
        self.begin, self.end, self.scope = begin, end, scope
        self.found = []

    def generic_visit(self, node):
        end = getattr(node, "end_lineno", None)
        if (end is not None and end < self.begin) or getattr(node, "lineno", self.begin) > self.end:
            return
        super().generic_visit(node)

    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and self.begin <= node.lineno <= self.end:
            symbol = lookup(self.scope, node.func.id)
            if symbol and symbol.is_global() and not symbol.is_assigned() and not symbol.is_declared_global():
                self.found.append((node.lineno, node.func.id))
        self.generic_visit(node)

    def visit_decl(self, node):
        matches = [child for child in self.scope.get_children()
                   if child.get_name() == node.name and child.get_lineno() == node.lineno]
        if len(matches) == 1:
            previous, self.scope = self.scope, matches[0]
            for stmt in node.body:
                self.visit(stmt)
            self.scope = previous

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = visit_decl

    def visit_nested_expression_scope(self, node):
        pass

    visit_Lambda = visit_ListComp = visit_DictComp = visit_SetComp = visit_GeneratorExp = visit_nested_expression_scope


def find_related(hits, sources, remaining):
    """Find definition lines reached by explicit imports from visible call sites."""
    @lru_cache(maxsize=12)
    def parse(path):
        try:
            text = sources[path]
            return ast.parse(text), symtable(text, path, "exec")
        except (SyntaxError, ValueError, RecursionError):
            return None

    found, seen = [], set()
    for hit in hits[:5]:
        if remaining <= 0 or len(found) >= 4:
            break
        path = hit["path"]
        if path not in sources or not (parsed := parse(path)):
            continue
        tree, scopes = parsed
        imports = import_map(path, tree, scopes, sources)
        if not imports:
            continue
        calls = Calls(hit["start_line"], hit["end_line"], scopes)
        try:
            calls.visit(tree)
        except RecursionError:
            continue
        for line, name in sorted(set(calls.found)):
            if remaining <= 0 or len(found) >= 4:
                break
            if name not in imports:
                continue
            target, definition, imported_at = imports[name]
            if line <= imported_at or not (target_ast := parse(target)):
                continue
            nodes = [node for node in target_ast[0].body
                     if isinstance(node, DECLARATIONS) and node.name == definition]
            dst = lookup(target_ast[1], definition)
            if (len(nodes) != 1 or not dst or not dst.is_namespace()
                    or dst.is_imported() or len(dst.get_namespaces()) != 1
                    or any(isinstance(node, ast.Name) and node.id == definition
                           and isinstance(node.ctx, (ast.Store, ast.Del))
                           for node in ast.walk(target_ast[0]))):
                continue
            start = nodes[0].lineno
            if ((target, start) in seen or any(
                    h["path"] == target and h["start_line"] <= start <= h["end_line"] for h in hits)):
                continue
            excerpt = source_lines(sources[target])[start - 1]
            size = len(excerpt.encode())
            if size > min(remaining, 256):
                continue
            found.append(dict(path=target, start_line=start, end_line=start, source=excerpt,
                              symbol=definition, from_path=path, from_line=line,
                              relation="python_import_reference"))
            remaining -= size
            seen.add((target, start))
    return found
