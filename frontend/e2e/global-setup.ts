import { execFileSync } from "node:child_process";

/** Tests register many accounts from one address; reset rate-limit counters in the local stack only. */
export default function globalSetup() {
  execFileSync("docker", ["compose", "exec", "-T", "redis", "sh", "-c",
    "redis-cli --scan --pattern 'rl:*' | xargs -r redis-cli del"], { cwd: "..", stdio: "inherit" });
}
