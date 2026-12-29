"""Проверка маршрута без зависимости от серверных моделей."""


def valid_http_route(document: dict, route: dict) -> bool:
    if not isinstance(route, dict) or set(route) != {"source", "router", "target", "service"}:
        return False
    if not all(isinstance(value, str) and value for value in route.values()):
        return False
    nodes = {node["id"]: node for node in document["nodes"]}
    if any(n["class"] != "l1" for n in nodes.values()):
        return False
    ids = (route["source"], route["router"], route["target"])
    if len(set(ids)) != 3 or not set(ids) <= nodes.keys():
        return False
    source, router, target = (nodes[key] for key in ids)
    if [len(n["interfaces"]) for n in (source, router, target)] != [1, 2, 1]:
        return False
    sides = {node["interfaces"][0]["network"] for node in (source, target)}
    if len(sides) != 2 or sides != {nic["network"] for nic in router["interfaces"]}:
        return False
    return any(s["id"] == route["service"] and s.get("implementation") == "static_http"
               and s.get("protocol") == "tcp" for s in target["services"])
