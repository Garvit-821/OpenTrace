import { formatDateTime, formatNumber, t } from "./index";

describe("i18n helper", () => {
  test("formats plurals, numbers, dates, and interpolates variables", () => {
    expect(t("projects.count", { count: 1 })).toBe("1 project");
    expect(t("projects.count", { count: 0 })).toBe("0 projects");
    expect(t("projects.count", { count: 5 })).toBe("5 projects");
    expect(t("projects.count", { count: 1234 })).toBe(`${formatNumber(1234)} projects`);
    expect(t("projects.countMore", { count: 2 })).toBe("2 projects loaded (more available)");
    expect(t("error.requestId", { id: "req_123" })).toBe("Request ID: req_123");
    expect(formatDateTime("2026-12-16T00:00:00Z")).not.toBe("");
    expect(formatDateTime("not-a-date")).toBe("not-a-date");
  });
});
