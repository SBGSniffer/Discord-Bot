import { readFile, rename, writeFile, mkdir } from "node:fs/promises";
import path from "node:path";
import { DATA_DIR } from "./state.js";

export type TemplateValue = string | TemplateValue[] | { [key: string]: TemplateValue };

export const TEMPLATE_FILE = path.join(DATA_DIR, "templates.json");
const DEFAULT_FILE = path.join(DATA_DIR, "templates.defaults.json");
const DEFAULTS: Record<string, TemplateValue> = {
  webtoon: {
    header: "👃 **Fresh School Bus Graveyard drop detected!**\n### {title}",
    footer: "{release_subtext}",
  },
  instagram: {
    header: "{role_mention}👃📸 **Fresh @lilredbeany post, sniffed out!**",
    footer: "> {caption}\n\n-# Posted on {posted_at} • School Bus Graveyard Official",
  },
  welcome: { message: "👃 New friend on the trail: welcome {member_mention} to **{guild}**!\n{emoji_line}\nCome on in, find your people, and make yourself at home." },
  leave: { message: "**{display_name}** has headed off from **{guild}**...\n{emoji_line}\nWe'll keep a spot open on the trail." },
  warn: { title: "Lunar Star • Warning Notice", body: "You have received a warning in **{guild}**.\n\n**Reason:** {reason}\n**Total warnings:** {warning_count}" },
  timeout: { title: "Lunar Star • Timeout Notice", body: "You have been timed out in **{guild}**.\n\n**Reason:** {reason}\n**Duration:** {duration}\n**Expires:** {expires}" },
  kick: { title: "Lunar Star • Kick Notice", body: "You have been kicked from **{guild}**.\n\n**Reason:** {reason}\n**Duration:** {duration}" },
  ban: { title: "Lunar Star • Ban Notice", body: "You have been banned from **{guild}**.\n\n**Reason:** {reason}" },
  dm: { title: "Lunar Star • Official Message", body: "Hello {user},\n\n{message}" },
  whois_panel: { title: "👃 WHO IS...? • Lunar Star Archive", description: "Pick a trail: *School Bus Graveyard* lore, Red's story, or how this hound ended up on the case." },
};

function merge(defaultValue: TemplateValue, value: unknown): TemplateValue {
  if (Array.isArray(defaultValue)) {
    if (!Array.isArray(value)) return structuredClone(defaultValue);
    return defaultValue.map((item, index) => merge(item, value[index]));
  }
  if (defaultValue && typeof defaultValue === "object") {
    const record = value && typeof value === "object" && !Array.isArray(value)
      ? value as Record<string, unknown>
      : {};
    return Object.fromEntries(Object.entries(defaultValue).map(([key, item]) =>
      [key, merge(item, record[key])]));
  }
  return typeof value === "string" ? value : defaultValue;
}

async function storedTemplates(): Promise<Record<string, TemplateValue>> {
  let defaults: Record<string, TemplateValue> = DEFAULTS;
  try {
    const bundled = JSON.parse(await readFile(DEFAULT_FILE, "utf8")) as unknown;
    if (!bundled || typeof bundled !== "object" || Array.isArray(bundled)) {
      throw new TypeError("templates.defaults.json must contain a JSON object.");
    }
    defaults = bundled as Record<string, TemplateValue>;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
  }
  let stored: unknown;
  try {
    stored = JSON.parse(await readFile(TEMPLATE_FILE, "utf8"));
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    return structuredClone(defaults);
  }
  if (!stored || typeof stored !== "object" || Array.isArray(stored)) {
    throw new TypeError("templates.json must contain a JSON object.");
  }
  const result: Record<string, TemplateValue> = {};
  const source = stored as Record<string, unknown>;
  for (const [key, value] of Object.entries(defaults)) result[key] = merge(value, source[key]);
  if (typeof source.welcome_banner_path === "string") result.welcome_banner_path = source.welcome_banner_path;
  return result;
}

export async function getTemplates(): Promise<Record<string, TemplateValue>> {
  return storedTemplates();
}

export async function getTemplate(name: string, page = 1): Promise<Record<string, string>> {
  const template = (await storedTemplates())[name];
  if (template === undefined) throw new Error(`Unknown template: ${name}`);
  const selected = Array.isArray(template) ? template[page - 1] : page === 1 ? template : undefined;
  if (!selected || typeof selected !== "object" || Array.isArray(selected)) {
    throw new RangeError(`Invalid ${name} template page ${page}.`);
  }
  return selected as Record<string, string>;
}

export async function formatTemplate(
  name: string,
  field: string,
  values: Record<string, string | number> = {},
): Promise<string> {
  const defaults = await storedDefaultTemplates();
  const format = (source: string): string => source.replace(/{{|}}|{([^{}]+)}/g, (placeholder, name: string | undefined) => {
    if (placeholder === "{{") return "{";
    if (placeholder === "}}") return "}";
    if (!name || !(name in values)) throw new Error(`Unknown placeholder ${placeholder}.`);
    return String(values[name]);
  });
  try {
    const current = await getTemplate(name);
    const fieldText = current[field];
    if (fieldText === undefined) throw new Error(`Missing template field: ${name}.${field}`);
    return format(fieldText);
  } catch (error) {
    console.warn(`Could not format ${name}.${field}; using its default text:`, error);
    const base = defaults[name];
    const defaultEntry = Array.isArray(base) ? base[0] : base;
    if (!defaultEntry || typeof defaultEntry !== "object" || Array.isArray(defaultEntry)) throw error;
    const fallback = defaultEntry[field];
    if (typeof fallback !== "string") throw error;
    try {
      return format(fallback);
    } catch (fallbackError) {
      console.error(`Could not format default ${name}.${field}:`, fallbackError);
      return fallback;
    }
  }
}

export async function saveTemplate(
  name: string,
  page: number,
  fields: Record<string, string>,
): Promise<void> {
  const templates = await storedTemplates();
  const entry = templates[name];
  if (entry === undefined) throw new Error(`Unknown template: ${name}`);
  const selected = Array.isArray(entry) ? entry[page - 1] : page === 1 ? entry : undefined;
  if (!selected || typeof selected !== "object" || Array.isArray(selected)) {
    throw new RangeError(`Invalid ${name} template page ${page}.`);
  }
  for (const [key, value] of Object.entries(fields)) {
    if (!(key in selected)) throw new Error(`Invalid ${name} template field: ${key}`);
    selected[key] = value;
  }
  await writeTemplates(templates);
}

export async function resetTemplate(name: string, page = 1): Promise<void> {
  const defaults = await storedDefaultTemplates();
  const templates = await storedTemplates();
  const value = defaults[name];
  if (value === undefined) throw new Error(`Unknown template: ${name}`);
  const current = templates[name];
  if (Array.isArray(value)) {
    if (!Number.isSafeInteger(page) || page < 1 || page > value.length) {
      throw new RangeError(`${name} has pages 1 through ${value.length}.`);
    }
    if (!Array.isArray(current)) throw new TypeError(`Stored ${name} template is invalid.`);
    current[page - 1] = structuredClone(value[page - 1]!);
  } else {
    if (page !== 1) throw new RangeError(`${name} only has page 1.`);
    templates[name] = structuredClone(value);
  }
  await writeTemplates(templates);
}

export async function saveWelcomeBannerPath(value: string | null): Promise<void> {
  const templates = await storedTemplates();
  if (value === null) delete templates.welcome_banner_path;
  else if (!value.trim()) throw new Error("Welcome banner path must be non-empty.");
  else templates.welcome_banner_path = value;
  await writeTemplates(templates);
}

async function writeTemplates(templates: Record<string, TemplateValue>): Promise<void> {
  await mkdir(DATA_DIR, { recursive: true });
  const temp = `${TEMPLATE_FILE}.${process.pid}.tmp`;
  try {
    await writeFile(temp, `${JSON.stringify(templates, null, 2)}\n`, "utf8");
    await rename(temp, TEMPLATE_FILE);
  } catch (error) {
    const { unlink } = await import("node:fs/promises");
    await unlink(temp).catch(() => undefined);
    throw error;
  }
}

async function storedDefaultTemplates(): Promise<Record<string, TemplateValue>> {
  try {
    return JSON.parse(await readFile(DEFAULT_FILE, "utf8")) as Record<string, TemplateValue>;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    return structuredClone(DEFAULTS);
  }
}
