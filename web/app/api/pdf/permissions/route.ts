import { join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, pdfField, problem, stemOf, SUMMARY_HEADER, text } from "@/lib/route";

export const runtime = "nodejs";

/** Restriction name (sent by the screen) → command option. */
const OPTIONS: Record<string, string> = {
  print: "--no-print",
  high_quality_print: "--low-res-print",
  copy: "--no-copy",
  edit: "--no-edit",
  annotate: "--no-annotate",
  forms: "--no-forms",
};

function passwordProblem(password: string, label: string): string | null {
  if (password.length > 127) return `${label} is too long (127 characters at most)`;
  if (/[\u0000-\u001f\u007f]/.test(password)) return `${label} contains characters that cannot be used`;
  return null;
}

function wrongPassword(error: unknown, given: string) {
  if (error instanceof DocToolsError && /password protected/i.test(error.message)) {
    return problem(given ? "Wrong password. Check it and try again." : "This PDF needs its password");
  }
  return handleError(error);
}

/**
 * show: JSON with the file's current restrictions.
 * apply: the PDF re-saved with AES-256 and the chosen restrictions (owner password required).
 * Passwords are passed only as command arguments (a local process) and never echoed back.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = text(form, "action");
  const password = String(form.get("password") ?? "");
  const owner = String(form.get("ownerPassword") ?? "");
  const user = String(form.get("userPassword") ?? "");
  const restrict = text(form, "restrict").split(",").filter(Boolean);

  if (!file) return problem("Choose a PDF file");
  if (action !== "show" && action !== "apply") return problem("Unknown action");
  const invalid =
    passwordProblem(password, "Password") ??
    passwordProblem(owner, "Owner password") ??
    passwordProblem(user, "Open password");
  if (invalid) return problem(invalid);

  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const args = ["pdf", "permissions", input];
      if (password) args.push(`--password=${password}`);

      if (action === "show") {
        return Response.json(JSON.parse(await doctools([...args, "--show", "--json"])));
      }

      if (!owner) return problem("Enter an owner password");
      if (user && user === owner) return problem("The open password must differ from the owner password");
      if (!restrict.length) return problem("Choose at least one restriction");
      const unknown = restrict.find((name) => !(name in OPTIONS));
      if (unknown) return problem(`Unknown restriction '${unknown}'`);

      const output = join(dir, "output.pdf");
      args.push(`--owner-password=${owner}`, "-o", output, ...restrict.map((name) => OPTIONS[name]));
      if (user) args.push(`--user-password=${user}`);
      const stdout = await doctools(args);
      const summary = /\(([^)]*)\)\s*$/m.exec(stdout.split(/\r?\n/)[0] ?? "")?.[1] ?? "";
      return fileResponse(output, `${stemOf(file)}-restricted.pdf`, { [SUMMARY_HEADER]: summary });
    });
  } catch (error) {
    return wrongPassword(error, password);
  }
}
