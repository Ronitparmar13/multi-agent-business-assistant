import { useRef, useState, type DragEvent } from "react";

import { AnalyticsApiError, type AnalyticsApiClient } from "../../services/analyticsApi";
import type { DatasetDetail } from "../../types/analytics";
import { CLIENT_MAX_UPLOAD_MB, formatBytes, validateUploadFile } from "./analyticsUtils";

interface DatasetUploadCardProps {
  client: AnalyticsApiClient;
  canUpload: boolean;
  onUploaded: (dataset: DatasetDetail) => void;
  onUnauthorized: () => void;
}

export function DatasetUploadCard({
  client,
  canUpload,
  onUploaded,
  onUnauthorized,
}: DatasetUploadCardProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [sheetName, setSheetName] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState<number>(0);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  function pickFile(file: File | null) {
    setError(null);
    setSuccessMsg(null);
    if (!file) {
      setSelectedFile(null);
      return;
    }
    const validationErr = validateUploadFile(file);
    if (validationErr) {
      setSelectedFile(null);
      setError(validationErr);
      return;
    }
    setSelectedFile(file);
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setIsDragging(false);
    if (!canUpload || uploading) return;
    const file = event.dataTransfer.files?.[0] ?? null;
    pickFile(file);
  }

  async function handleUpload() {
    if (!selectedFile || !canUpload) return;
    setUploading(true);
    setProgress(0);
    setError(null);
    setSuccessMsg(null);
    try {
      const created = await client.uploadDataset(selectedFile, {
        sheetName: selectedFile.name.toLowerCase().endsWith(".xlsx") ? sheetName : undefined,
        onProgress: setProgress,
      });
      setSuccessMsg(
        `Uploaded "${created.original_filename}" (${created.row_count.toLocaleString()} rows × ${created.column_count} cols).`
      );
      setSelectedFile(null);
      setSheetName("");
      if (inputRef.current) inputRef.current.value = "";
      onUploaded(created);
    } catch (err) {
      if (err instanceof AnalyticsApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to upload dataset.");
    } finally {
      setUploading(false);
    }
  }

  return (
    <section className="card" aria-labelledby="upload-dataset-heading">
      <h2 id="upload-dataset-heading">Upload Dataset</h2>
      <p className="muted" style={{ marginBlockStart: 0 }}>
        Supported: CSV (UTF-8 / Windows-1252) and Excel (<code>.xlsx</code>, non-macro), up to{" "}
        {CLIENT_MAX_UPLOAD_MB} MB. Files are validated, profiled, and stored inside your workspace.
      </p>

      {!canUpload && (
        <div className="banner banner-info" style={{ marginBlockEnd: "0.75rem" }}>
          Your role is read-only. Uploading requires <code>analyst</code>,{" "}
          <code>business_owner</code>, <code>owner</code>, or <code>admin</code>.
        </div>
      )}

      <div
        className={`dropzone ${isDragging ? "dropzone-active" : ""} ${!canUpload ? "dropzone-disabled" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          if (canUpload && !uploading) setIsDragging(true);
        }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={handleDrop}
      >
        <input
          ref={inputRef}
          id="dataset-file-input"
          type="file"
          accept=".csv,.xlsx"
          disabled={!canUpload || uploading}
          onChange={(e) => pickFile(e.target.files?.[0] ?? null)}
          className="sr-only"
        />
        <p style={{ margin: 0, fontWeight: 600 }}>
          {selectedFile ? selectedFile.name : "Drag & drop a CSV or XLSX file here"}
        </p>
        <p className="muted" style={{ margin: "0.25rem 0 0.75rem", fontSize: "0.85rem" }}>
          {selectedFile ? formatBytes(selectedFile.size) : "Or browse from your computer"}
        </p>
        <button
          type="button"
          className="btn-outline"
          disabled={!canUpload || uploading}
          onClick={() => inputRef.current?.click()}
        >
          Choose file
        </button>
      </div>

      {selectedFile && selectedFile.name.toLowerCase().endsWith(".xlsx") && (
        <div className="field" style={{ marginBlockStart: "0.75rem" }}>
          <label htmlFor="upload-sheet-input">Excel worksheet name (optional)</label>
          <input
            id="upload-sheet-input"
            type="text"
            placeholder="Defaults to first worksheet"
            value={sheetName}
            disabled={uploading}
            onChange={(e) => setSheetName(e.target.value)}
          />
        </div>
      )}

      {uploading && (
        <div style={{ marginBlockStart: "0.75rem" }} aria-live="polite">
          <div className="progress-track">
            <div className="progress-fill" style={{ width: `${progress}%` }} />
          </div>
          <span className="muted" style={{ fontSize: "0.82rem" }}>
            Uploading and profiling dataset… {progress}%
          </span>
        </div>
      )}

      {error && (
        <div role="alert" className="banner banner-error" style={{ marginBlockStart: "0.75rem" }}>
          {error}
        </div>
      )}

      {successMsg && (
        <div role="status" className="banner banner-success" style={{ marginBlockStart: "0.75rem" }}>
          {successMsg}
        </div>
      )}

      <div style={{ marginBlockStart: "0.85rem", display: "flex", gap: "0.5rem" }}>
        <button
          type="button"
          className="btn-primary"
          disabled={!canUpload || !selectedFile || uploading}
          onClick={handleUpload}
        >
          {uploading ? "Uploading…" : "Upload & profile"}
        </button>
        {selectedFile && !uploading && (
          <button type="button" className="btn-outline" onClick={() => pickFile(null)}>
            Clear
          </button>
        )}
      </div>
    </section>
  );
}
