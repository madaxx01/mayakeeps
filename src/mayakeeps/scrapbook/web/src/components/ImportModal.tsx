import React, { useRef, useState } from "react";
import { FileUp, Loader2, Sparkles } from "lucide-react";
import type { VibeOption } from "../types";
import { Modal } from "./Modal";

interface ImportModalProps {
  defaultDate: string;
  vibes: Record<string, VibeOption>;
  defaultVibe: string;
  onClose: () => void;
  onSubmit: (payload: {
    date: string;
    title: string;
    text: string;
    auto_illustrate: boolean;
    vibe: string;
  }) => Promise<void>;
}

export const ImportModal: React.FC<ImportModalProps> = ({
  defaultDate,
  vibes,
  defaultVibe,
  onClose,
  onSubmit,
}) => {
  const [date, setDate] = useState(defaultDate);
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [vibe, setVibe] = useState(defaultVibe);
  const [autoIllustrate, setAutoIllustrate] = useState(true);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const handleLoadTextFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const content = await f.text();
    setText(content);
    const match = f.name.match(/(\d{4}-\d{2}-\d{2})/);
    if (match) setDate(match[1]);
    if (!title) setTitle(f.name.replace(/\.(txt|md)$/i, ""));
  };

  const handleSubmit = async () => {
    if (!text.trim()) return;
    setBusy(true);
    try {
      await onSubmit({
        date,
        title: title.trim(),
        text: text.trim(),
        auto_illustrate: autoIllustrate,
        vibe,
      });
      onClose();
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal titleId="import-modal-title" onClose={onClose}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h2 id="import-modal-title">Write or Import Journal Entry</h2>
          <button
            className="btn btn-sm"
            onClick={() => fileRef.current?.click()}
            type="button"
          >
            <FileUp size={14} /> Import .txt / .md
          </button>
          <input
            ref={fileRef}
            type="file"
            accept=".txt,.md,text/plain,text/markdown"
            style={{ display: "none" }}
            onChange={handleLoadTextFile}
          />
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "1fr 1.5fr", gap: 10 }}>
          <label className="field-label">
            Date
            <input
              type="date"
              className="field-input"
              value={date}
              onChange={(e) => setDate(e.target.value)}
            />
          </label>
          <label className="field-label">
            Optional Page Title
            <input
              className="field-input"
              placeholder="e.g. Autumn Bike Ride in Forest Park"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </label>
        </div>

        <label className="field-label">
          Journal Entry
          <textarea
            className="field-textarea"
            placeholder="Write about your day or paste an existing journal entry..."
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </label>

        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 10,
            flexWrap: "wrap",
          }}
        >
          <label
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 7,
              fontSize: "0.83rem",
              cursor: "pointer",
            }}
          >
            <input
              type="checkbox"
              checked={autoIllustrate}
              onChange={(e) => setAutoIllustrate(e.target.checked)}
            />
            Generate custom stickers right away
          </label>

          {autoIllustrate && (
            <select
              className="vibe-select"
              value={vibe}
              onChange={(e) => setVibe(e.target.value)}
            >
              {Object.entries(vibes).map(([k, v]) => (
                <option key={k} value={k}>
                  {v.name}
                </option>
              ))}
            </select>
          )}
        </div>

        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 4 }}>
          <button className="btn" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            className="btn btn-primary"
            onClick={handleSubmit}
            disabled={busy || !text.trim()}
          >
            {busy ? <Loader2 size={14} className="spin" /> : <Sparkles size={14} />}
            {busy
              ? autoIllustrate
                ? "Saving & Painting Stickers..."
                : "Saving..."
              : autoIllustrate
              ? "Save & Illustrate"
              : "Save Entry"}
          </button>
        </div>
    </Modal>
  );
};
