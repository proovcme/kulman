"""Common report and graph primitives for independent, read-only checks."""

from collections import Counter, defaultdict, deque
from typing import Annotated

from pydantic import Field

from .model import Key, Strict

NonNeg = Annotated[float, Field(ge=0, strict=True)]
Positive = Annotated[float, Field(gt=0, strict=True)]


class Report:
    def __init__(self):
        self.issues = []

    def flag(self, code, **context):
        self.issues.append(dict(code=code, **context))

    def result(self, scope, **metrics):
        return dict(
            status="review" if self.issues else "ok",
            scope=scope,
            issues=self.issues,
            counts=dict(Counter(i["code"] for i in self.issues)),
            **metrics,
        )


def unique(values):
    duplicates = [k for k, n in Counter(values).items() if n > 1]
    if duplicates:
        raise ValueError(f"Дубли ключей: {duplicates[:5]}")


class Link(Strict):
    id: Key
    start: Key
    end: Key


def reachable(graph, root, closed=()):
    seen = {root}
    queue = deque([root])
    while queue:
        for edge in graph[queue.popleft()]:
            if edge.id not in closed and edge.end not in seen:
                seen.add(edge.end)
                queue.append(edge.end)
    return seen


def tree(report, root, edges):
    """Report invalid supply trees without assuming a geometric intersection is a junction."""
    unique(e.id for e in edges)
    graph = defaultdict(list)
    incoming = Counter(e.end for e in edges)
    for e in edges:
        graph[e.start].append(e)
    nodes = set(graph) | set(incoming) | {root}
    missing = nodes - reachable(graph, root)
    if missing:
        report.flag("DISCONNECTED", nodes=sorted(missing))
    for node in sorted(nodes):
        if incoming[node] != int(node != root):
            report.flag("INVALID_PARENT_COUNT", node=node, count=incoming[node])
    return graph, nodes, {n for n in nodes if not graph[n]}
