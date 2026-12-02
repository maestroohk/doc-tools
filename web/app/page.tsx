import PdfPagePicker from "@/components/PdfPagePicker";

export default function Home() {
  return (
    <main className="shell">
      <header className="masthead">
        <h1>doctools</h1>
        <p>Remove or keep PDF pages. Files are processed on this computer and never uploaded anywhere.</p>
      </header>
      <PdfPagePicker />
    </main>
  );
}
