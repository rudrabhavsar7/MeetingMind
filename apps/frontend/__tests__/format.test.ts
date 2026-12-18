import { describe, expect, it } from "vitest";
import { formatDuration } from "@/lib/format";

describe("formatDuration", () => {
  it.each([
    [45, "45s"],
    [60, "1m"],
    [93, "1m 33s"],
    [599.6, "10m"],
    [1500, "25m"],
    [3599, "1h 0m"],
    [3900, "1h 5m"],
  ])("%s seconds reads %s", (seconds, text) => {
    expect(formatDuration(seconds)).toBe(text);
  });
});
