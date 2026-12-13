import ToolGallery from "@/components/ToolGallery";

export default function Home() {
  return (
    <>
      <header className="page-head">
        <h1>Document tools</h1>
        <p>Pick a tool. Files are processed on this computer and never uploaded anywhere.</p>
      </header>
      <ToolGallery />
    </>
  );
}
