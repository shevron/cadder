// What the page shows, as its address says it: #/assembly/machine/frame/end_left?slide_position=0.3 or
// #/part/bracket.

export type View = { type: "assembly"; name: string } | { type: "part"; id: string } | { type: "none" };

interface Route {
  view: View;
  values: Record<string, number>; // the parameters that are not at their defaults
  selection: string; // a node path
}

function encodePath(path: string): string {
  return path.split("/").map(encodeURIComponent).join("/");
}

export function hashOf(view: View, values: Record<string, number>, selection: string): string {
  if (view.type === "none") {
    return "#/";
  }
  if (view.type === "part") {
    return `#/part/${encodeURIComponent(view.id)}`;
  }
  const path = `#/assembly/${encodeURIComponent(view.name)}${selection ? `/${encodePath(selection)}` : ""}`;
  const query = new URLSearchParams(Object.entries(values).map(([k, v]) => [k, String(v)])).toString();
  return query ? `${path}?${query}` : path;
}

export function parseHash(hash: string): Route {
  const [route = "", query = ""] = hash.replace(/^#\/?/, "").split("?");
  const [type = "", name, ...rest] = route.split("/").map(decodeURIComponent);
  const values: Record<string, number> = {};
  for (const [key, value] of new URLSearchParams(query)) {
    if (Number.isFinite(Number(value))) {
      values[key] = Number(value);
    }
  }
  return { view: viewOf(type, name), values, selection: rest.join("/") };
}

function viewOf(type: string, name: string | undefined): View {
  if (type === "assembly" && name) {
    return { type: "assembly", name };
  }
  return type === "part" && name ? { type: "part", id: name } : { type: "none" };
}
