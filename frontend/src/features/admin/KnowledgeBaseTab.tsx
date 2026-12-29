import { useCallback, useEffect, useState, type ChangeEvent } from "react";

import type { KnowledgeDocItem, PlatformApiClient } from "../../services/platformApi";

interface KnowledgeBaseTabProps {
  platformClient: PlatformApiClient;
}

export function KnowledgeBaseTab({ platformClient }: KnowledgeBaseTabProps) {
  const [docs, setDocs] = useState<KnowledgeDocItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await platformClient.listKbDocuments();
      setDocs(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load Knowledge Base documents.");
    } finally {
      setLoading(false);
    }
  }, [platformClient]);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setUploading(true);
    setError(null);
    setNotice(null);
    try {
      const created = await platformClient.uploadKbPdf(file);
      setNotice(
        `Indexed "${created.filename}" (${created.page_count ?? 0} pages, ${created.chunk_count ?? 0} chunks) into Support ChromaDB.`
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "PDF upload failed.");
    } finally {
      setUploading(false);
    }
  }

  async function handleDelete(doc: KnowledgeDocItem) {
    setError(null);
    setNotice(null);
    try {
      await platformClient.deleteKbDocument(doc.id);
      setNotice(`Deleted "${doc.filename}" and removed its indexed chunks.`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed.");
    }
  }

  return (
    <section className="card stack">
      <div className="row space-between">
        <div>
          <h3 style={{ marginBlockEnd: "0.15rem" }}>Support RAG Knowledge Base Manager</h3>
          <p className="muted" style={{ margin: 0 }}>
            Upload new PDFs to extract text, chunk, and embed into ChromaDB immediately. Bundled
            baseline NovaTech PDFs are protected from accidental deletion.
          </p>
        </div>
        <div className="row">
          <label className="btn-primary btn-sm file-upload-label">
            {uploading ? "Indexing PDF..." : "Upload PDF"}
            <input
              type="file"
              accept="application/pdf,.pdf"
              disabled={uploading}
              onChange={(e) => void handleFileChange(e)}
              hidden
            />
          </label>
          <button type="button" className="btn-outline btn-sm" onClick={() => void load()} disabled={loading}>
            Refresh
          </button>
        </div>
      </div>

      {error && <div role="alert" className="banner banner-error">{error}</div>}
      {notice && <div className="banner banner-success">{notice}</div>}

      <div className="table-wrapper" tabIndex={0}>
        <table>
          <caption>Knowledge base documents</caption>
          <thead>
            <tr>
              <th>Filename</th>
              <th>Type</th>
              <th>Size</th>
              <th>Pages / Chunks</th>
              <th>Uploaded by</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody>
            {docs.map((doc) => (
              <tr key={doc.id}>
                <td><strong>{doc.filename}</strong></td>
                <td>
                  <span className={`badge ${doc.is_bundled ? "badge-info" : "badge-ok"}`}>
                    {doc.is_bundled ? "Bundled baseline" : "Uploaded"}
                  </span>
                </td>
                <td className="mono">{(doc.file_size_bytes / 1024).toFixed(1)} KB</td>
                <td className="mono">
                  {doc.page_count !== null ? `${doc.page_count}p / ${doc.chunk_count ?? 0}c` : "Indexed"}
                </td>
                <td className="mono">{doc.uploaded_by}</td>
                <td>
                  {doc.is_bundled ? (
                    <span className="muted">Protected</span>
                  ) : (
                    <button
                      type="button"
                      className="btn-danger btn-sm"
                      onClick={() => void handleDelete(doc)}
                    >
                      Delete
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
