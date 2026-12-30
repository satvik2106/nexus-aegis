import { describe, expect, it } from "vitest";
import { layout } from "@/features/telemetry/topology";
import type { Service } from "@/types/api";

const svc = (key: string, depends_on: string[] = []) => ({ key, depends_on }) as Service;

describe("topology layout", () => {
  it("puts callers above what they depend on", () => {
    const p = layout([svc("gateway", ["api"]), svc("api", ["db"]), svc("db"), svc("queue")]);
    expect(p.gateway.y).toBeLessThan(p.api.y);
    expect(p.api.y).toBeLessThan(p.db.y);
    expect(p.db.y).toBe(p.queue.y);
  });

  it("survives a dependency cycle", () => {
    const p = layout([svc("a", ["b"]), svc("b", ["a"])]);
    expect(Object.keys(p)).toEqual(expect.arrayContaining(["a", "b"]));
  });
});
