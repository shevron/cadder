// Human labels for field keys, in one place. Unknown keys: underscores become spaces and the first
// letter is capitalized ("max_height" -> "Max height").

const LABELS: Record<string, string> = {
  path: "Path",
  parts: "Parts",
  size: "Size",
  volume: "Volume",
  material: "Material",
  materials: "Materials",
  mass: "Mass",
  profile: "Print profile",
  print_profile: "Print profile",
  build_dir: "Build direction",
  build_direction: "Build direction",
  material_axis: "Material axis",
  frame: "Frame",
  structural: "Structural",
  source: "Source",
  quantity: "In this assembly",
};

export function label(key: string): string {
  const known = LABELS[key];
  if (known) {
    return known;
  }
  const text = key.replace(/_/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}
