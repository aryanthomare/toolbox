export const specsToText = (specs) => Object.entries(specs).map(([name, value]) => `${name}: ${value}`).join("\n");

/** Read "Name: value" lines. Text that wasn't edited returns the original, so saving can't change it. */
export function readSpecs(text, original) {
  if (text === specsToText(original)) return original;
  const specs = {};
  for (const line of text.split("\n").filter((l) => l.trim())) {
    const at = line.indexOf(":");
    const name = line.slice(0, at).trim();
    if (at < 1 || !name) throw new Error(`Write each spec as "Name: value". Check: ${line.trim()}`);
    if (Object.hasOwn(specs, name)) throw new Error(`"${name}" is listed twice. Combine the two lines.`);
    specs[name] = line.slice(at + 1).trim();
  }
  return specs;
}
