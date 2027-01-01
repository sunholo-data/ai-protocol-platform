import { describe, expect, it } from "vitest";
import { readDriveFields } from "../driveCopy";
import { changedSinceSaved, readDriveSave } from "../driveSave";

describe("readDriveSave", () => {
  it("reads the link a save left, and nothing without a file", () => {
    expect(readDriveSave({ fileId: "g1", viewUrl: "https://drive.google.com/file/d/g1/view", as: "google", title: "Plan", parentId: "root", savedAt: "2026-12-07T10:00:00Z", savedVersion: 4, copies: 2 })).toEqual({
      fileId: "g1",
      viewUrl: "https://drive.google.com/file/d/g1/view",
      as: "google",
      title: "Plan",
      parentId: "root",
      savedAt: "2026-12-07T10:00:00Z",
      savedVersion: 4,
      copies: 2,
    });
    expect(readDriveSave(null)).toBeNull();
    expect(readDriveSave({ title: "no file" })).toBeNull();
  });
});

it("changed since saved means a later version than the one saved", () => {
  const save = readDriveSave({ fileId: "g1", savedVersion: 2 })!;
  expect(changedSinceSaved(save, 3)).toBe(true);
  expect(changedSinceSaved(save, 2)).toBe(false);
  expect(changedSinceSaved(save, undefined)).toBe(false);
  expect(changedSinceSaved({ ...save, savedVersion: null }, 3)).toBe(false);
  expect(changedSinceSaved(null, 3)).toBe(false);
});

it("reads an edited Drive copy's fields", () => {
  const fields = readDriveFields({
    source: "drive",
    sourceState: "edited",
    driveEditedAt: "2026-12-07T09:00:00Z",
    sourceRef: { fileId: "f1", originalModifiedTime: "2026-12-07T15:10:00Z" },
  });
  expect(fields).toMatchObject({ sourceState: "edited", driveEditedAt: "2026-12-07T09:00:00Z", sourceRef: { originalModifiedTime: "2026-12-07T15:10:00Z" } });
});
