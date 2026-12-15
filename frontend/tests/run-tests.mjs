import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const frontendRoot = path.resolve(import.meta.dirname, "..");
const outDir = path.join(frontendRoot, ".tmp-tests");
const tscBin = require.resolve("typescript/bin/tsc", { paths: [frontendRoot] });

fs.rmSync(outDir, { recursive: true, force: true });

try {
  execFileSync(
    process.execPath,
    [
      tscBin,
      "--target",
      "ES2022",
      "--module",
      "commonjs",
      "--moduleResolution",
      "node",
      "--esModuleInterop",
      "--strict",
      "--skipLibCheck",
      "--outDir",
      outDir,
      path.join("tests", "p2p-calculator.test.ts"),
      path.join("tests", "ui-layout-and-copy.test.ts"),
      path.join("tests", "matrix-utils.test.ts"),
      path.join("tests", "statement-filters.test.ts"),
      path.join("tests", "p2p-panels.test.ts"),
      path.join("tests", "p2p-positioning.test.ts"),
      path.join("tests", "accounting-filters.test.ts"),
    ],
    { cwd: frontendRoot, stdio: "inherit" }
  );

  execFileSync(
    process.execPath,
    [
      "--test",
      path.join(outDir, "tests", "p2p-calculator.test.js"),
      path.join(outDir, "tests", "ui-layout-and-copy.test.js"),
      path.join(outDir, "tests", "matrix-utils.test.js"),
      path.join(outDir, "tests", "statement-filters.test.js"),
      path.join(outDir, "tests", "p2p-panels.test.js"),
      path.join(outDir, "tests", "p2p-positioning.test.js"),
      path.join(outDir, "tests", "accounting-filters.test.js"),
    ],
    { cwd: frontendRoot, stdio: "inherit" }
  );
} finally {
  fs.rmSync(outDir, { recursive: true, force: true });
}
