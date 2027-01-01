import { describe, expect, it } from "vitest";
import { readDriveFields, safeDriveUrl, updatedSinceSeen } from "../driveCopy";

describe("readDriveFields", () => {
  it("reads a Drive copy's record", () => {
    const fields = readDriveFields({
      source: "drive",
      driveFileId: "file-1",
      sourceState: "kept",
      sourceRef: { fileId: "file-1", viewUrl: "https://drive.google.com/file/d/file-1/view", path: ["Finance", 7], checkedAt: 1796640000, keptReason: "gone" },
      driveUpdatedAt: "2026-12-07T10:00:00+00:00",
    });
    expect(fields).toMatchObject({
      driveFileId: "file-1",
      sourceState: "kept",
      driveUpdatedAt: "2026-12-07T10:00:00+00:00",
      sourceRef: { fileId: "file-1", path: ["Finance"], checkedAt: 1796640000, checkFailedAt: null, approvalAskedAt: null, keptReason: "gone" },
    });
    expect(fields.driveSeenAt).toBeUndefined();
  });

  it("adds nothing to any other document", () => {
    expect(readDriveFields({ source: "uploaded", sourceRef: { fileId: "x" } })).toEqual({});
  });
});

describe("updatedSinceSeen", () => {
  it("is true only when an update came in after the last opening", () => {
    expect(updatedSinceSeen({ driveUpdatedAt: "2026-12-07T10:00:00Z" })).toBe(true);
    expect(updatedSinceSeen({ driveUpdatedAt: "2026-12-07T10:00:00Z", driveSeenAt: "2026-12-07T09:00:00Z" })).toBe(true);
    expect(updatedSinceSeen({ driveUpdatedAt: "2026-12-07T10:00:00Z", driveSeenAt: "2026-12-07T11:00:00Z" })).toBe(false);
    expect(updatedSinceSeen({})).toBe(false);
  });
});

it("only lets an http(s) link through", () => {
  expect(safeDriveUrl("https://drive.google.com/x")).toBe("https://drive.google.com/x");
  expect(safeDriveUrl("javascript:alert(1)")).toBeUndefined();
  expect(safeDriveUrl("")).toBeUndefined();
});
