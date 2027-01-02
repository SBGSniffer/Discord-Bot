import { appendFile, mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { DATA_DIR } from "./state.js";

const MAX_LOG_BYTES = 1024 * 1024;
let configured = false;

export function configureLogging(): void {
  if (configured) return;
  configured = true;
  const originalWarn = console.warn.bind(console);
  const originalError = console.error.bind(console);
  const originalInfo = console.info.bind(console);
  const logPath = path.join(DATA_DIR, "bot.log");
  const emit = async (level: string, args: unknown[]): Promise<void> => {
    await mkdir(DATA_DIR, { recursive: true });
    const line = `${new Date().toISOString()} ${level}: ${args.map((item) => item instanceof Error ? item.stack ?? item.message : String(item)).join(" ")}\n`;
    let size = 0;
    try {
      size = (await readFile(logPath)).byteLength;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    }
    if (size + Buffer.byteLength(line) > MAX_LOG_BYTES) await writeFile(logPath, "", "utf8");
    await appendFile(logPath, line, "utf8");
  };
  console.warn = (...args: unknown[]) => {
    originalWarn(...args);
    void emit("WARNING", args).catch((error) => originalError("Could not write warning log:", error));
  };
  console.error = (...args: unknown[]) => {
    originalError(...args);
    void emit("ERROR", args).catch((error) => originalError("Could not write error log:", error));
  };
  console.info = (...args: unknown[]) => {
    originalInfo(...args);
  };
}
