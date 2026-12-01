import { execFile } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";

// Pi loads the personal rules without a skill-frontmatter startup hook.

interface StartContext {
  customType: string;
  content: string;
  display: boolean;
}

interface PiApi {
  on(event: "session_start", handler: () => void): void;
  sendMessage(message: StartContext, options: { deliverAs: "nextTurn" }): void;
}

export default function (pi: PiApi) {
  pi.on("session_start", () => {
    execFile(
      "sh",
      [join(homedir(), ".pi", "agent", "skills", "valentin-mode", "version.sh")],
      { timeout: 5000, env: process.env },
      (_error: Error | null, stdout: string) => {
        const text = `${(stdout || "").trim()}
This session runs /valentin-mode, which is built on pstack poteto-mode. Follow poteto-mode first: read its SKILL.md, playbooks, principles, unslop and verification steps before doing the work.
Read ~/.pi/agent/skills/valentin-mode/SKILL.md in full before your first reply.`;
        pi.sendMessage(
          { customType: "vstack-valentin-mode", content: text, display: false },
          { deliverAs: "nextTurn" },
        );
      },
    );
  });
}
