import { join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, pdfField, problem, stemOf } from "@/lib/route";

export const runtime = "nodejs";

/** Passwords are passed only as command arguments (a local process) and never echoed back. */
function passwordField(form: FormData, name: string): string {
  return String(form.get(name) ?? "");
}

function passwordProblem(password: string, label = "Password"): string | null {
  if (password.length > 127) return `${label} is too long (127 characters at most)`;
  if (/[\u0000-\u001f\u007f]/.test(password)) return `${label} contains characters that cannot be used`;
  return null;
}

/** Turn "input.pdf is password protected; pass --password" into something a person can act on. */
function wrongPassword(error: unknown, given: string) {
  if (error instanceof DocToolsError && /password protected/i.test(error.message)) {
    return problem(given ? "Wrong password. Check it and try again." : "This PDF needs its password");
  }
  return handleError(error);
}

/** protect: save a copy that needs `newPassword` to open. unlock: save a copy without a password. */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = String(form.get("action") ?? "");
  const password = passwordField(form, "password");
  const newPassword = passwordField(form, "newPassword");

  if (!file) return problem("Choose a PDF file");
  if (action !== "protect" && action !== "unlock") return problem("Unknown action");
  if (action === "protect" && !newPassword) return problem("Enter the new password");
  if (action === "unlock" && !password) return problem("Enter the PDF's current password");
  const invalid = passwordProblem(password) ?? passwordProblem(newPassword, "New password");
  if (invalid) return problem(invalid);

  const suffix = action === "protect" ? "protected" : "unlocked";
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, "output.pdf");
      const args = ["pdf", action, input, "-o", output];
      if (password) args.push(`--password=${password}`);
      // "--" so a new password that starts with "-" is not read as an option.
      if (action === "protect") args.push("--", newPassword);
      await doctools(args);
      return fileResponse(output, `${stemOf(file)}-${suffix}.pdf`);
    });
  } catch (error) {
    return wrongPassword(error, password);
  }
}
