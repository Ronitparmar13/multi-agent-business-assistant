import type {
  DatasetDetail,
  DatasetPreview,
  DatasetProfile,
  DatasetSummary,
  ScalarValue,
} from "../../types/analytics";

export const ALLOWED_UPLOAD_EXTENSIONS = [".csv", ".xlsx"] as const;
export const CLIENT_MAX_UPLOAD_MB = 25;

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatScalar(value: ScalarValue | undefined): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return "—";
    if (Number.isInteger(value)) return value.toLocaleString();
    return value.toLocaleString(undefined, { maximumFractionDigits: 2 });
  }
  return value;
}

export function formatShortLabel(label: string, maxLen = 14): string {
  if (label.length <= maxLen) return label;
  return `${label.slice(0, Math.max(1, maxLen - 1))}…`;
}

export function validateUploadFile(file: File): string | null {
  const lowerName = file.name.toLowerCase();
  const allowed = ALLOWED_UPLOAD_EXTENSIONS.some((ext) => lowerName.endsWith(ext));
  if (!allowed) {
    return "Unsupported file format. Please choose a .csv or .xlsx file.";
  }
  if (file.size === 0) {
    return "The selected file is empty.";
  }
  if (file.size > CLIENT_MAX_UPLOAD_MB * 1024 * 1024) {
    return `File exceeds the ${CLIENT_MAX_UPLOAD_MB} MB upload limit.`;
  }
  return null;
}

export function buildSuggestedQuestions(profile: DatasetProfile): string[] {
  const suggestions: string[] = ["Summarize the dataset", "Identify missing values"];
  const numCol = profile.numeric_columns[0];
  const secondNum = profile.numeric_columns[1];
  const catCol = profile.categorical_columns[0];
  const dateCol = profile.datetime_columns[0];

  if (numCol) {
    suggestions.push(`What is the total and average ${numCol.replaceAll("_", " ")}?`);
  }
  if (numCol && catCol) {
    suggestions.push(
      `Compare ${numCol.replaceAll("_", " ")} across ${catCol.replaceAll("_", " ")}`
    );
    suggestions.push(
      `Show the top 5 ${catCol.replaceAll("_", " ")} by ${numCol.replaceAll("_", " ")}`
    );
  }
  if (dateCol && numCol) {
    suggestions.push(
      `Generate a chart of monthly ${numCol.replaceAll("_", " ")}`
    );
    suggestions.push(
      `Find unusual changes in ${numCol.replaceAll("_", " ")}`
    );
  }
  if (numCol && secondNum) {
    suggestions.push(
      `Show the relationship between ${numCol.replaceAll("_", " ")} and ${secondNum.replaceAll("_", " ")}`
    );
  }
  return suggestions.slice(0, 8);
}

export function computeNiceTicks(minVal: number, maxVal: number, count = 4): number[] {
  if (!Number.isFinite(minVal) || !Number.isFinite(maxVal)) return [0];
  if (minVal === maxVal) {
    return minVal === 0 ? [0, 1] : [0, minVal];
  }
  const span = maxVal - minVal;
  const step = span / count;
  const ticks: number[] = [];
  for (let i = 0; i <= count; i += 1) {
    ticks.push(minVal + step * i);
  }
  return ticks;
}

export interface DatasetSelectionState {
  selectedId: string | null;
  selectedDetail: DatasetDetail | null;
  activeSheet: string | null;
  activeProfile: DatasetProfile | null;
  preview: DatasetPreview | null;
}

export const initialDatasetSelection: DatasetSelectionState = {
  selectedId: null,
  selectedDetail: null,
  activeSheet: null,
  activeProfile: null,
  preview: null,
};

/**
 * Return the worksheet badge label for a dataset row.
 * Uses ``activeSheet`` strictly for the currently selected dataset so other
 * datasets preserve their persisted default ``sheet_name`` metadata and a
 * dataset switch never leaks the prior dataset's selected worksheet.
 */
export function resolveDisplayedSheet(
  dataset: Pick<DatasetSummary, "id" | "sheet_name">,
  selectedId: string | null,
  activeSheet: string | null
): string | null {
  if (dataset.id === selectedId && activeSheet !== null) {
    return activeSheet;
  }
  return dataset.sheet_name;
}

export function beginDatasetSelection(
  prev: DatasetSelectionState,
  datasetId: string,
  sheetOverride?: string
): DatasetSelectionState {
  const isSameDataset = prev.selectedId === datasetId;
  if (isSameDataset && sheetOverride !== undefined) {
    // Immediately update activeSheet for the selected dataset while preview reloads.
    return {
      ...prev,
      activeSheet: sheetOverride,
      preview: null,
    };
  }
  // Switching datasets clears prior dataset's sheet/profile/preview immediately
  // so another dataset's worksheet selection can never bleed across datasets.
  return {
    selectedId: datasetId,
    selectedDetail: isSameDataset ? prev.selectedDetail : null,
    activeSheet: null,
    activeProfile: isSameDataset ? prev.activeProfile : null,
    preview: null,
  };
}

export function applyDatasetLoaded(
  prev: DatasetSelectionState,
  detail: DatasetDetail
): DatasetSelectionState {
  if (prev.selectedId !== detail.id) {
    return prev;
  }
  const resolvedSheet = detail.profile.sheet_name ?? detail.sheet_name;
  return {
    selectedId: detail.id,
    selectedDetail: detail,
    activeSheet: resolvedSheet,
    activeProfile: detail.profile,
    preview: detail.preview,
  };
}

export function applyDatasetLoadFailed(
  prev: DatasetSelectionState,
  datasetId: string,
  sheetOverride?: string
): DatasetSelectionState {
  if (prev.selectedId !== datasetId) {
    return prev;
  }
  if (sheetOverride !== undefined && prev.selectedDetail?.id === datasetId) {
    // Restore the last successfully loaded worksheet so badge & detail stay aligned.
    const fallbackSheet =
      prev.selectedDetail.profile.sheet_name ?? prev.selectedDetail.sheet_name;
    return {
      ...prev,
      activeSheet: fallbackSheet,
      preview: prev.selectedDetail.preview,
    };
  }
  return initialDatasetSelection;
}

export function applyUploadedDatasetSelection(created: DatasetDetail): DatasetSelectionState {
  return {
    selectedId: created.id,
    selectedDetail: created,
    activeSheet: created.profile.sheet_name ?? created.sheet_name,
    activeProfile: created.profile,
    preview: created.preview,
  };
}

export function applyPreviewLoaded(
  prev: DatasetSelectionState,
  datasetId: string,
  preview: DatasetPreview
): DatasetSelectionState {
  if (prev.selectedId !== datasetId) {
    return prev;
  }
  return {
    ...prev,
    preview,
  };
}

export function clearDeletedDatasetSelection(
  prev: DatasetSelectionState,
  deletedDatasetId: string
): DatasetSelectionState {
  if (prev.selectedId !== deletedDatasetId) {
    return prev;
  }
  return initialDatasetSelection;
}
