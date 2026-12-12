// Local demo launcher. Only local dependencies are used, and both listeners are loopback-only.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { createServer } from "node:net";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const project = fileURLToPath(new URL("../", import.meta.url));
const ui = join(project, "frontend");
const api = join(project, "backend");
const python = join(api, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const next = join(ui, "node_modules/next/dist/bin/next");
const host = "127.0.0.1";
const children = new Set();
let stopping = false;
function stop(code) {
  if (stopping) return;
  stopping = true;
  process.exitCode = code;
  for (const child of children) child.kill("SIGTERM");
}
function run(binary, args, cwd) {
  const child = spawn(binary, args, { cwd, stdio: "inherit", env: {...process.env, NEXT_TELEMETRY_DISABLED:"1"} });
  children.add(child);
  child.once("error", (error) => { console.error(error.message); stop(1); });
  child.once("exit", (code) => { children.delete(child); stop(code ?? 1); });
}
async function checkPort(port) {
  await new Promise((resolve, reject) => {
    const socket = createServer();
    socket.once("error", () => reject(new Error("Port " + port + " is unavailable. Close any previous demo first.")));
    socket.listen(port, host, () => socket.close(resolve));
  });
}
try {
  if (!existsSync(python) || !existsSync(next)) throw new Error("Complete both installation steps in README.md first.");
  await checkPort(8000);
  await checkPort(3000);
  process.once("SIGINT", () => stop(0));
  process.once("SIGTERM", () => stop(0));
  run(python, ["-m", "uvicorn", "main:app", "--host", host, "--port", "8000"], api);
  const mode = process.argv.includes("--built") ? ["start"] : ["dev", "--webpack"];
  run(process.execPath, [next, ...mode, "--hostname", host, "--port", "3000"], ui);
} catch (error) {
  console.error(error.message);
  stop(1);
}
