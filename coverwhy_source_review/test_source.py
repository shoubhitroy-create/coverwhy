"""Selected test-source intent, not actual test collection, execution or outcomes."""
from __future__ import annotations
import ast
from collections import Counter
import re
from .core import Source, Evidence, Fn, definitions, own_nodes, qualified, shape

def collected_classes(s: Source) -> tuple[set[tuple[str, ...]], set[tuple[str, ...]]]:
    """Classes that default pytest/unittest naming collects, and the unittest ones.

    unittest classes are collected whatever their name. A base is recognised by a
    final name ending in TestCase, directly or through classes in this file.
    """
    def unittest_class(key: tuple[str, ...]) -> bool:
        pending, seen = [key], set()
        while pending:
            current = pending.pop()
            node = s.definitions.get(current)
            if current in seen or not isinstance(node, ast.ClassDef):
                continue
            seen.add(current)
            for base in node.bases:
                name = qualified(base)
                if name is None:
                    continue
                parts = tuple(name.split("."))
                for scope in ((*current[:-1], *parts), parts):
                    if scope != current and isinstance(s.definitions.get(scope), ast.ClassDef):
                        pending.append(scope)
                        break
                else:
                    if parts[-1].endswith("TestCase"):
                        return True
        return False
    classes = [key for key, node in s.definitions.items() if isinstance(node, ast.ClassDef)]
    cases = {key for key in classes if unittest_class(key)}
    collected: set[tuple[str, ...]] = set()
    for key in sorted(classes, key=len):
        # pytest descends into nested classes of plain test classes only.
        parent = key[:-1]
        if (not parent or parent in collected and parent not in cases) and (key[-1].startswith("Test") or key in cases):
            collected.add(key)
    return collected, cases

def test_members(s: Source):
    e,rows=definitions(s)
    collected,_=collected_classes(s)
    def candidate(key):
        # Both runners default to the method prefix "test", not "test_".
        return key[-1].startswith("test") and (len(key)==1 or key[:-1] in collected)
    e.ambiguous={key for key in e.ambiguous if candidate(key)}
    # Mixins and unrecognised bases may still be collected: unresolved, never silent.
    e.unknown+=len({key[:-1] for key,node in s.definitions.items() if isinstance(node,Fn)
                    and len(key)>1 and key[-1].startswith("test") and key[:-1] not in collected})
    return e,[(key,node) for key,node in rows if candidate(key)]

def marked_tests(s: Source):
    """Collected tests plus their classes: a class decorator applies to each test.

    A class keeps its own identity, so adding or removing one test changes no class record.
    """
    e,rows=test_members(s)
    collected,_=collected_classes(s)
    dropped,classes=definitions(s,True)
    e.ambiguous.update((*key,"<class>") for key in dropped.ambiguous & collected)
    return e,rows+[((*key,"<class>"),node) for key,node in classes if key in collected]

def marker(node):
    return qualified(node.func if isinstance(node,ast.Call) else node)

def fixture_cycles(s: Source) -> Evidence:
    """Cycles in the explicit, unrenamed local pytest.fixture parameter graph."""
    e, rows = definitions(s)
    fixtures: dict[str, tuple[int, tuple[str, ...]]] = {}
    for key, fn in rows:
        if len(key) != 1:
            continue
        declarations = [d for d in fn.decorator_list if marker(d) == "pytest.fixture"]
        if not declarations:
            continue
        if len(fn.decorator_list) != 1:
            e.unknown += 1
            continue
        decorator = declarations[0]
        if isinstance(decorator, ast.Call) and (
            decorator.args or any(kw.arg is None or kw.arg == "name" for kw in decorator.keywords)
        ):
            e.unknown += 1
            continue
        # Pytest's automatic argument contract does not request positional-only or
        # defaulted positional/keyword-only parameters. A same-name parameter can
        # intentionally request a parent fixture overridden by this declaration.
        args = fn.args
        required_positional = (args.posonlyargs + args.args)[:len(args.posonlyargs) + len(args.args) - len(args.defaults)]
        params = tuple(p.arg for p in required_positional[len(args.posonlyargs):]) + tuple(
            p.arg for p, default in zip(args.kwonlyargs, args.kw_defaults) if default is None
        )
        if len(set(params)) != len(params):
            e.unknown += 1
            continue
        if key[0] in params:
            e.unknown += 1
        fixtures[key[0]] = (fn.lineno, tuple(p for p in params if p != key[0]))
    graph = {name: tuple(sorted(p for p in params if p in fixtures)) for name, (_, params) in fixtures.items()}
    reverse: dict[str, list[str]] = {name: [] for name in graph}
    for source, destinations in graph.items():
        for destination in destinations:
            reverse[destination].append(source)
    # Iterative strongly connected components, avoiding input-sized recursion.
    visited: set[str] = set()
    finished: list[str] = []
    for name in graph:
        pending = [(name, False)]
        while pending:
            node, done = pending.pop()
            if done:
                finished.append(node)
            elif node not in visited:
                visited.add(node)
                pending.append((node, True))
                pending.extend((other, False) for other in graph[node] if other not in visited)
    visited.clear()
    for name in reversed(finished):
        if name in visited:
            continue
        group: set[str] = set()
        stack = [name]
        while stack:
            node = stack.pop()
            if node in visited:
                continue
            visited.add(node)
            group.add(node)
            stack.extend(other for other in reverse[node] if other not in visited)
        if len(group) < 2 and name not in graph[name]:
            continue
        edges = tuple(sorted((a, b) for a in group for b in graph[a] if b in group))
        identity = tuple(sorted(group))
        e.add(identity, edges, {"written_cycle_members": len(group),
                                "within_cycle_dependency_edges": len(edges)},
              min(fixtures[node][0] for node in group))
    return e

def selection_markers(s: Source) -> Evidence:
    e,rows=marked_tests(s)
    known={"pytest.mark.skip":"skip","pytest.mark.skipif":"skip_if","pytest.mark.xfail":"expected_failure",
           "unittest.skip":"skip","unittest.skipIf":"skip_if","unittest.skipUnless":"skip_unless","unittest.expectedFailure":"expected_failure"}
    for key,fn in rows:
        counts: Counter[tuple[str, str]] = Counter()
        for d in fn.decorator_list:
            m=marker(d)
            if m in known:
                counts[(known[m],shape(d))]+=1
        for (kind,form),count in counts.items():
            e.add((*key,kind,form),count,{"selection_marker":kind,"declarations":count},fn.lineno)
    return e

def parameter_cases(s: Source) -> Evidence:
    e,rows=marked_tests(s)
    for key,fn in rows:
        ordinal=0
        for d in fn.decorator_list:
            if marker(d)!="pytest.mark.parametrize":
                continue
            ordinal+=1
            if not isinstance(d,ast.Call) or len(d.args)<2:
                e.unknown+=1
                continue
            names,values=d.args[:2]
            named=isinstance(names,ast.Constant) and isinstance(names.value,str) or isinstance(names,(ast.Tuple,ast.List)) and all(isinstance(x,ast.Constant) and isinstance(x.value,str) for x in names.elts)
            if not named or not isinstance(values,(ast.List,ast.Tuple)):
                e.unknown+=1
                continue
            # Expressions are not evaluated; star expansion makes count unknown.
            if any(isinstance(x,ast.Starred) for x in values.elts):
                e.unknown+=1
                continue
            e.add((*key,str(ordinal)),(shape(names),shape(values)),{"literal_container_case_expressions":len(values.elts)},fn.lineno)
    return e

def fixture_lifetime(s: Source) -> Evidence:
    e,rows=definitions(s)
    allowed={"function","class","module","package","session"}
    for key,fn in rows:
        for d in fn.decorator_list:
            if marker(d)!="pytest.fixture":
                continue
            scope="function"
            autouse=False
            if isinstance(d,ast.Call):
                settings={kw.arg:kw.value for kw in d.keywords}
                if None in settings or d.args:
                    e.unknown+=1
                    continue
                if "scope" in settings:
                    n=settings["scope"]
                    if not isinstance(n,ast.Constant) or not isinstance(n.value,str) or n.value not in allowed:
                        e.unknown+=1
                        continue
                    scope=n.value
                if "autouse" in settings:
                    n=settings["autouse"]
                    if not isinstance(n,ast.Constant) or not isinstance(n.value,bool):
                        e.unknown+=1
                        continue
                    autouse=n.value
            e.add(key,(scope,autouse),{"written_fixture_scope":scope,"written_autouse":autouse},fn.lineno)
    return e

def fixture_usage(s: Source) -> Evidence:
    e,rows=marked_tests(s)
    for key,fn in rows:
        for d in fn.decorator_list:
            if marker(d)!="pytest.mark.usefixtures":
                continue
            if not isinstance(d,ast.Call) or d.keywords or not all(isinstance(n,ast.Constant) and isinstance(n.value,str) for n in d.args):
                e.unknown+=1
                continue
            for val in d.args:
                assert isinstance(val, ast.Constant)
                identity=(*key,val.value)
                if identity not in e.records:e.add(identity,True,{"explicit_fixture_marker":True},fn.lineno)
    return e

_OTHER_ASSERT=re.compile(r"assert(?:[A-Z]|_[A-Za-z0-9])\w*")
def assertion_shapes(s: Source) -> Evidence:
    e,rows=test_members(s)
    known={"assertEqual","assertNotEqual","assertTrue","assertFalse","assertIs","assertIsNone","assertIn","assertNotIn","assertGreater","assertLess"}
    for key,fn in rows:
        counts: Counter[str]=Counter()
        for n in own_nodes(fn):
            if isinstance(n,ast.Assert):counts["bare_assert"]+=1
            elif isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and isinstance(n.func.value,ast.Name) and n.func.value.id=="self":
                if n.func.attr in known:counts["known_self_assertion_spelling"]+=1
                # assertIsInstance, assertContains, assert_ok: visible, not vouched for.
                elif _OTHER_ASSERT.fullmatch(n.func.attr):counts["other_self_assert_spelling"]+=1
        if counts:e.add(key,dict(counts),dict(counts),fn.lineno)
    return e

def expectations(s: Source, warnings: bool) -> Evidence:
    e,rows=test_members(s)
    known=({"pytest.warns","self.assertWarns","self.assertWarnsRegex"} if warnings else
           {"pytest.raises","self.assertRaises","self.assertRaisesRegex"})
    for key,fn in rows:
        counts: Counter[tuple[str, str, bool]] = Counter()
        for n in own_nodes(fn):
            if not isinstance(n,ast.Call) or qualified(n.func) not in known:
                continue
            name=qualified(n.func)
            expected=n.args[0] if n.args else next((x.value for x in n.keywords if x.arg in ("expected_exception","expected_warning")),None)
            if expected is None:
                e.unknown+=1
                continue
            # pytest calls it match, unittest's *Regex methods expected_regex.
            keyword="expected_regex" if name and name.endswith("Regex") else "match"
            pattern=next((k.value for k in n.keywords if k.arg==keyword), None)
            if name and name.endswith("Regex") and len(n.args)>1:
                pattern=n.args[1]
            counts[(shape(expected),shape(pattern),pattern is not None)]+=1
        for (typ,pat,haspat),count in counts.items():
            e.add((*key,typ,pat),count,{"message_pattern_written":haspat,"expectation_sites":count},fn.lineno)
    return e

def exception_expectations(s: Source) -> Evidence:
    return expectations(s,False)

def warning_expectations(s: Source) -> Evidence:
    return expectations(s,True)

def mock_targets(s: Source) -> Evidence:
    e,rows=marked_tests(s)
    known={"unittest.mock.patch","mock.patch","unittest.mock.patch.object","mock.patch.object"}
    for key,fn in rows:
        counts: Counter[tuple[str, ...]] = Counter()
        nodes=[*fn.decorator_list,*(own_nodes(fn) if isinstance(fn,Fn) else [])]
        for n in nodes:
            if isinstance(n,ast.Call) and qualified(n.func) in known:
                if not n.args:
                    e.unknown+=1
                    continue
                method=qualified(n.func)
                target=n.args[0]
                if method and method.endswith(".object"):
                    if len(n.args)<2:
                        e.unknown+=1
                        continue
                    signature: tuple[str, ...] = ("attribute",shape(target),shape(n.args[1]))
                elif isinstance(target,ast.Constant) and isinstance(target.value,str):
                    signature=("literal_target",shape(target))
                else:
                    e.unknown+=1
                    continue
                counts[signature]+=1
        for signature,count in counts.items():
            e.add((*key,*signature),count,{"written_patch_target_kind":signature[0],"sites":count},fn.lineno)
    return e

def warning_filters(s: Source) -> Evidence:
    e,rows=marked_tests(s)
    for key,fn in rows:
        counts: Counter[str] = Counter()
        for d in fn.decorator_list:
            if marker(d)!="pytest.mark.filterwarnings":
                continue
            if not isinstance(d,ast.Call) or d.keywords or not all(isinstance(x,ast.Constant) and isinstance(x.value,str) for x in d.args):
                e.unknown+=1
                continue
            for value in d.args:
                assert isinstance(value, ast.Constant) and isinstance(value.value, str)
                counts[value.value]+=1
        for val,count in counts.items():
            e.add((*key,val),count,{"literal_warning_filter":True,"declarations":count},fn.lineno)
    return e

WORKFLOWS={
 "local-fixture-dependency-cycles":("Did explicit same-module fixture parameter dependency cycles change?",fixture_cycles,"Direct sole pytest.fixture decorator, no name alias, exact required non-positional-only local parameter spellings only. Self-name references may resolve to parent fixtures and are inconclusive. No plugin, class, imported, dynamic or runtime fixture resolution."),
 "test-selection-markers":("Did explicitly written skip or expected-failure markers change?",selection_markers,"Literal pytest/unittest decorator spellings only, no actual skipped/xfail outcomes or predicate evaluation."),
 "test-parametrized-inputs":("Did selected literal-container parametrization declarations change?",parameter_cases,"Counts written expressions, not executed cases; aliases, fixtures, dynamic or starred data unresolved."),
 "fixture-lifetime-markers":("Did explicit pytest fixture scope/autouse declarations change?",fixture_lifetime,"Direct pytest.fixture spelling and supported literal scope/autouse only, no plugin resolution or fixture execution."),
 "test-fixture-markers":("Did explicit literal usefixtures attachments change?",fixture_usage,"Exact written marker names only, not inferred dependency injection or fixture availability."),
 "test-assertion-sites":("Did recognized source-level assertion sites change?",assertion_shapes,"Bare assert and selected self.assert* spellings only; no strength, execution, or test adequacy assessment."),
 "test-exception-expectations":("Did written expected exception or message-match expressions change?",exception_expectations,"Recognized pytest.raises/unittest assertRaises spellings and arguments only, no exceptions raised or regex execution."),
 "test-warning-expectations":("Did written expected warning or message-match expressions change?",warning_expectations,"Recognized pytest.warns/unittest assertWarns spellings only; no warning capture or regex execution."),
 "test-mock-targets":("Did explicitly written mock patch targets change?",mock_targets,"Recognized qualified mock.patch/patch.object spellings only. Targets private, no patching, runtime imports or resolution."),
 "test-warning-filters":("Did literal warning filtering marker declarations change?",warning_filters,"Literal pytest.mark.filterwarnings arguments only; does not evaluate warning filtering or test outcomes."),
}
