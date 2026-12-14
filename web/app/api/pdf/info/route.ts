import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { handleError, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 300;

/** Document info: { info, report } where info is `doctools pdf inspect --json` and report is the text version. */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const password = text(form, "password");
  if (!file) return problem("Choose a PDF file");

  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, `${stemOf(file)}.pdf`);
      const args = ["pdf", "inspect", input, ...(password ? ["-p", password] : [])];
      const [json, report] = await Promise.all([doctools([...args, "--json"]), doctools(args)]);
      const info = JSON.parse(json);
      info.file.name = file.name;
      return Response.json({ info, report: report.replace(/^.*\r?\n/, `${file.name}\n`) });
    });
  } catch (error) {
    return handleError(error);
  }
}
