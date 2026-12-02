import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle, X } from "lucide-react";
import { api } from "../lib/api";

export default function AddToDatasetModal({
  open,
  onClose,
  initialInput,
  initialExpectedOutput,
  sourceTraceId,
  sourceSpanId,
}: {
  open: boolean;
  onClose: () => void;
  initialInput: unknown;
  initialExpectedOutput: unknown;
  sourceTraceId: string;
  sourceSpanId?: string | null;
}) {
  const qc = useQueryClient();
  const datasetsQ = useQuery({ queryKey: ["datasets"], queryFn: () => api.listDatasets(), enabled: open });
  const datasets = datasetsQ.data?.items ?? [];

  const [mode, setMode] = useState<"existing" | "new">(datasets.length > 0 ? "existing" : "new");
  const [datasetId, setDatasetId] = useState("");
  const [newName, setNewName] = useState("");
  const [inputText, setInputText] = useState("");
  const [expectedText, setExpectedText] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [savedDatasetId, setSavedDatasetId] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setErr(null);
    setSavedDatasetId(null);
    setInputText(JSON.stringify(initialInput ?? null, null, 2));
    setExpectedText(initialExpectedOutput === undefined ? "" : JSON.stringify(initialExpectedOutput, null, 2));
  }, [open, initialInput, initialExpectedOutput]);

  useEffect(() => {
    if (!open) return;
    if (datasets.length > 0 && !datasetId) {
      setDatasetId(datasets[0].id);
      setMode("existing");
    } else if (datasets.length === 0) {
      setMode("new");
    }
  }, [open, datasets, datasetId]);

  const mut = useMutation({
    mutationFn: async () => {
      let parsedInput: unknown;
      let parsedExpected: unknown = null;
      try {
        parsedInput = JSON.parse(inputText || "null");
      } catch (e) {
        throw new Error(`Input JSON: ${(e as Error).message}`);
      }
      if (expectedText.trim()) {
        try {
          parsedExpected = JSON.parse(expectedText);
        } catch (e) {
          throw new Error(`Expected output JSON: ${(e as Error).message}`);
        }
      }
      const metadata = {
        source_trace_id: sourceTraceId,
        ...(sourceSpanId ? { source_span_id: sourceSpanId } : {}),
      };
      if (mode === "new") {
        const ds = await api.createDataset({
          name: newName.trim(),
          items: [{ input: parsedInput, expected_output: parsedExpected, metadata }],
        });
        return ds.id;
      }
      await api.addDatasetItem(datasetId, {
        input: parsedInput,
        expected_output: parsedExpected,
        metadata,
      });
      return datasetId;
    },
    onSuccess: (id) => {
      qc.invalidateQueries({ queryKey: ["datasets"] });
      qc.invalidateQueries({ queryKey: ["dataset", id] });
      setSavedDatasetId(id);
    },
    onError: (e) => setErr((e as Error).message),
  });

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" role="dialog" aria-label="Add to dataset">
      <div className="w-full max-w-lg rounded-lg border border-line bg-panel p-4 shadow-xl">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold">Add to Evaluation Dataset</h2>
          <button className="btn-ghost" onClick={onClose} aria-label="Close modal">
            <X className="h-4 w-4" />
          </button>
        </div>

        {savedDatasetId ? (
          <div className="space-y-3 py-2 text-sm">
            <div className="flex items-center gap-2 text-ok">
              <CheckCircle className="h-4 w-4" />
              <span>Saved item to dataset.</span>
            </div>
            <div className="flex items-center gap-2">
              <Link className="btn text-accent" to="/eval" onClick={onClose}>
                Open Eval Studio
              </Link>
              <button className="btn-ghost" onClick={onClose}>Done</button>
            </div>
          </div>
        ) : (
          <div className="space-y-3">
            <div className="flex gap-2">
              <button
                type="button"
                className={`btn flex-1 justify-center ${mode === "existing" ? "!border-accent text-accent" : ""}`}
                disabled={datasets.length === 0}
                onClick={() => setMode("existing")}
              >
                Existing dataset ({datasets.length})
              </button>
              <button
                type="button"
                className={`btn flex-1 justify-center ${mode === "new" ? "!border-accent text-accent" : ""}`}
                onClick={() => setMode("new")}
              >
                New dataset
              </button>
            </div>

            {mode === "existing" ? (
              <select
                aria-label="Target dataset"
                className="field w-full"
                value={datasetId}
                onChange={(e) => setDatasetId(e.target.value)}
              >
                {datasets.map((ds) => (
                  <option key={ds.id} value={ds.id}>
                    {ds.name} ({ds.item_count} items)
                  </option>
                ))}
              </select>
            ) : (
              <input
                aria-label="New dataset name"
                className="field w-full"
                placeholder="Dataset name (e.g. regression-cases)"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
              />
            )}

            <div>
              <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">Input (JSON)</div>
              <textarea
                aria-label="Dataset input"
                className="field min-h-[84px] w-full font-mono text-xs"
                value={inputText}
                onChange={(e) => setInputText(e.target.value)}
              />
            </div>

            <div>
              <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">Expected Output (JSON, optional)</div>
              <textarea
                aria-label="Dataset expected output"
                className="field min-h-[84px] w-full font-mono text-xs"
                value={expectedText}
                onChange={(e) => setExpectedText(e.target.value)}
              />
            </div>

            {err && <div className="text-xs text-err">{err}</div>}

            <div className="flex justify-end gap-2">
              <button className="btn-ghost" onClick={onClose}>Cancel</button>
              <button
                className="btn"
                disabled={mut.isPending || (mode === "new" ? !newName.trim() : !datasetId)}
                onClick={() => mut.mutate()}
              >
                {mut.isPending ? "Saving…" : "Save to Dataset"}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
