import sharp from "sharp";
import gifenc from "gifenc";

export const MAX_BANNER_BYTES = 8 * 1024 * 1024;
export const MAX_BANNER_WIDTH = 1080;
export const MAX_BANNER_HEIGHT = 576;
export const BANNER_FORMATS: Record<string, string> = {
  ".gif": "gif",
  ".png": "png",
  ".jpg": "jpeg",
  ".jpeg": "jpeg",
};

function escapeXml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;",
  })[character]!);
}

export async function inspectBanner(filename: string, data: Buffer): Promise<{ width: number; height: number }> {
  const extension = filename.toLowerCase().match(/\.[^.]+$/)?.[0] ?? "";
  const expected = BANNER_FORMATS[extension];
  if (!expected) throw new Error(`Unsupported image extension ${extension || "(none)"}.`);
  let metadata: sharp.Metadata;
  try {
    metadata = await sharp(data, { animated: false }).metadata();
  } catch {
    throw new Error("The uploaded file is not a valid image.");
  }
  if (metadata.format !== expected) throw new Error(`The file contents do not match the ${extension} extension.`);
  if (!metadata.width || !metadata.height) throw new Error("The uploaded image has no dimensions.");
  if (data.byteLength > MAX_BANNER_BYTES) throw new Error("The image exceeds the 8 MB file-size limit.");
  if (metadata.width > MAX_BANNER_WIDTH || metadata.height > MAX_BANNER_HEIGHT) {
    throw new Error("The image exceeds the maximum 1080×576 resolution.");
  }
  return { width: metadata.width, height: metadata.height };
}

function memberOverlay(name: string, count: number, isWelcome: boolean): Buffer {
  const line1 = isWelcome ? `${name} just joined the server!` : `${name} just left the server...`;
  const line2 = isWelcome ? `Member #${count}` : `Members remaining: ${count}`;
  const svg = `<svg width="900" height="450" xmlns="http://www.w3.org/2000/svg"><style>text{font-family:Arial,sans-serif;font-weight:bold;fill:white;paint-order:stroke;stroke:#111;stroke-width:5px;text-anchor:middle}</style><text x="450" y="315" font-size="42">${escapeXml(line1)}</text><text x="450" y="370" font-size="30">${escapeXml(line2)}</text></svg>`;
  return Buffer.from(svg);
}

async function avatarLayer(avatar: Buffer): Promise<Buffer> {
  const image = await sharp(avatar).resize(170, 170, { fit: "cover" }).png().toBuffer();
  const circle = Buffer.from('<svg width="180" height="180"><circle cx="90" cy="90" r="87" fill="white"/><circle cx="90" cy="90" r="82" fill="black"/></svg>');
  return sharp(circle).composite([{ input: image, left: 5, top: 5 }]).png().toBuffer();
}

async function staticCard(background: Buffer, avatar: Buffer, name: string, count: number, isWelcome: boolean): Promise<Buffer> {
  const layers = await Promise.all([avatarLayer(avatar), memberOverlay(name, count, isWelcome)]);
  return sharp(background)
    .resize(900, 450, { fit: "cover" })
    .composite([
      { input: Buffer.from('<svg width="900" height="450"><rect width="900" height="450" fill="black" fill-opacity=".45"/></svg>') },
      { input: layers[0], left: 360, top: 38 },
      { input: layers[1] },
    ])
    .png()
    .toBuffer();
}

export async function renderMemberCard(
  background: Buffer,
  avatar: Buffer,
  name: string,
  memberCount: number,
  isWelcome: boolean,
): Promise<Buffer> {
  return staticCard(background, avatar, name, memberCount, isWelcome);
}

export async function renderAnimatedMemberCard(
  gif: Buffer,
  avatar: Buffer,
  name: string,
  memberCount: number,
  isWelcome: boolean,
): Promise<Buffer> {
  const metadata = await sharp(gif, { animated: true }).metadata();
  const pages = metadata.pages ?? 1;
  if (!metadata.width || !(metadata.pageHeight ?? metadata.height)) {
    throw new Error("The configured welcome GIF has invalid dimensions.");
  }
  const overlay = await avatarLayer(avatar);
  const textOverlay = memberOverlay(name, memberCount, isWelcome);
  const frameDelays = metadata.delay ?? [];
  const encoder = gifenc.GIFEncoder();
  for (let page = 0; page < pages; page += 1) {
    const frame = await sharp(gif, { page, pages: 1 })
      .resize(900, 450, { fit: "cover" })
      .composite([
        { input: Buffer.from('<svg width="900" height="450"><rect width="900" height="450" fill="black" fill-opacity=".45"/></svg>') },
        { input: overlay, left: 360, top: 38 },
        { input: textOverlay },
      ])
      .ensureAlpha()
      .raw()
      .toBuffer();
    const palette = gifenc.quantize(frame, 256);
    encoder.writeFrame(gifenc.applyPalette(frame, palette), 900, 450, {
      palette,
      delay: frameDelays[page] ?? 100,
      repeat: 0,
      transparent: false,
    });
  }
  encoder.finish();
  return Buffer.from(encoder.bytes());
}

export async function validateBanner(filename: string, data: Buffer): Promise<void> {
  await inspectBanner(filename, data);
}
