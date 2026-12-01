/**
 * MAVE Orchestrator Background Service Manager
 *
 * Automatically checks, boots, monitors, and gracefully shuts down the
 * local FastAPI/uvicorn orchestrator daemon so end-users never have to run terminal commands.
 */

import { ChildProcess, spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import { app } from "electron";

export interface OrchestratorStatus {
  running: boolean;
  mode: "attached" | "spawned" | "offline";
  url: string;
  pid?: number;
  error?: string;
}

export class OrchestratorService {
  private child: ChildProcess | null = null;
  private mode: "attached" | "spawned" | "offline" = "offline";
  private readonly targetUrl: string;
  private readonly port: number;

  constructor(targetUrl = "http://127.0.0.1:9000") {
    this.targetUrl = targetUrl.replace(/\/$/, "");
    try {
      const parsed = new URL(this.targetUrl);
      this.port = parseInt(parsed.port || "9000", 10);
    } catch {
      this.port = 9000;
    }
  }

  async isHealthy(): Promise<boolean> {
    try {
      const res = await fetch(`${this.targetUrl}/health`, {
        signal: AbortSignal.timeout(1500),
      });
      return res.ok;
    } catch {
      return false;
    }
  }

  getStatus(): OrchestratorStatus {
    return {
      running: this.mode === "attached" || (this.mode === "spawned" && this.child !== null && !this.child.killed),
      mode: this.mode,
      url: this.targetUrl,
      pid: this.child?.pid,
    };
  }

  async ensureRunning(): Promise<boolean> {
    // 1. Check if an external or previously launched instance is already healthy
    if (await this.isHealthy()) {
      this.mode = "attached";
      console.log(`[MAVE] Orchestrator is already active at ${this.targetUrl} (attached)`);
      return true;
    }

    // 2. Discover working directory and execution command
    const { cwd, executable, args } = this.resolveExecutionTarget();
    console.log(`[MAVE] Bootstrapping background orchestrator daemon via ${executable} in ${cwd}...`);

    try {
      this.child = spawn(executable, args, {
        cwd,
        env: {
          ...process.env,
          PYTHONUNBUFFERED: "1",
          MAVE_DATA_DIR: process.env.MAVE_DATA_DIR || join(homedir(), ".mave"),
          HOST: "0.0.0.0",
          PORT: String(this.port),
        },
        stdio: ["ignore", "pipe", "pipe"],
      });

      this.mode = "spawned";

      this.child.stdout?.on("data", (chunk) => {
        const line = chunk.toString().trim();
        if (line) console.log(`[orchestrator:out] ${line}`);
      });

      this.child.stderr?.on("data", (chunk) => {
        const line = chunk.toString().trim();
        if (line) console.error(`[orchestrator:err] ${line}`);
      });

      this.child.on("exit", (code, signal) => {
        console.warn(`[MAVE] Orchestrator process exited with code ${code}, signal ${signal}`);
        if (this.mode === "spawned") {
          this.mode = "offline";
          this.child = null;
        }
      });

      // 3. Poll for readiness up to 30 seconds
      const startTime = Date.now();
      while (Date.now() - startTime < 30_000) {
        if (await this.isHealthy()) {
          console.log(`[MAVE] Orchestrator is verified healthy at ${this.targetUrl} (took ${Date.now() - startTime}ms)`);
          return true;
        }
        await new Promise((r) => setTimeout(r, 500));
      }

      console.error("[MAVE] Orchestrator did not respond to /health within 30 seconds");
      return false;
    } catch (err: any) {
      console.error("[MAVE] Failed to spawn orchestrator:", err);
      this.mode = "offline";
      return false;
    }
  }

  stop(): void {
    if (this.child && !this.child.killed) {
      console.log(`[MAVE] Terminating spawned orchestrator daemon (pid ${this.child.pid})...`);
      try {
        this.child.kill("SIGTERM");
      } catch {
        /* ignore */
      }
      this.child = null;
      this.mode = "offline";
    }
  }

  async restart(): Promise<boolean> {
    this.stop();
    await new Promise((r) => setTimeout(r, 1000));
    return this.ensureRunning();
  }

  private resolveExecutionTarget(): { cwd: string; executable: string; args: string[] } {
    // Check possible locations for the orchestrator Python source / package
    const candidates = [
      // Packaged app resources:
      join(process.resourcesPath || "", "services", "orchestrator"),
      // Development monorepo layout:
      resolve(app.getAppPath(), "../../services/orchestrator"),
      resolve(__dirname, "../../../services/orchestrator"),
      join(homedir(), ".mave", "orchestrator"),
    ];

    let cwd = candidates.find((dir) => existsSync(dir) && existsSync(join(dir, "pyproject.toml"))) || candidates[1];

    // Priority 1: User or environment custom python/uv executable
    if (process.env.MAVE_PYTHON_EXEC) {
      return {
        cwd,
        executable: process.env.MAVE_PYTHON_EXEC,
        args: ["-m", "uvicorn", "os1_orchestrator.app:app", "--host", "0.0.0.0", "--port", String(this.port)],
      };
    }

    // Priority 2: Local virtualenv uvicorn
    const venvUvicornCandidates = [
      join(cwd, ".venv", "bin", "uvicorn"),
      join(homedir(), ".mave", "venv", "bin", "uvicorn"),
      join(cwd, ".venv", "Scripts", "uvicorn.exe"),
    ];
    for (const venvUvicorn of venvUvicornCandidates) {
      if (existsSync(venvUvicorn)) {
        return {
          cwd,
          executable: venvUvicorn,
          args: ["os1_orchestrator.app:app", "--host", "0.0.0.0", "--port", String(this.port)],
        };
      }
    }

    // Priority 3: Global uv runner
    return {
      cwd,
      executable: "uv",
      args: ["run", "uvicorn", "os1_orchestrator.app:app", "--host", "0.0.0.0", "--port", String(this.port)],
    };
  }
}
