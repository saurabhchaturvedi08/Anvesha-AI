"use client";

import type { ImportResult } from "@anvesha/api-client";
import { useMutation } from "@tanstack/react-query";
import { BookMarkedIcon, FileUpIcon } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Callout, Spinner } from "@/components/ui/feedback";
import { FieldHint, Input, Label, Select } from "@/components/ui/input";
import { api, describeError, describeImport, importReferences, unwrap } from "@/lib/api";
import { cn } from "@/lib/utils";

type Mode = "file" | "zotero";

const STATUS_LABELS: Record<string, string> = {
  added: "Added",
  already_saved: "Already saved",
  abstract_only: "Abstract only",
  skipped: "Skipped",
  failed: "Failed",
};

/** Import references from a reference-manager export or straight from a Zotero library. */
export function ImportReferencesButton({
  projectId,
  onImported,
}: {
  projectId: string;
  onImported: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<Mode>("file");
  const [result, setResult] = useState<ImportResult | null>(null);
  const [libraryType, setLibraryType] = useState<"user" | "group">("user");
  const [libraryId, setLibraryId] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [collection, setCollection] = useState("");
  const [limit, setLimit] = useState("25");
  const fileInput = useRef<HTMLInputElement>(null);

  const finish = (data: ImportResult) => {
    setResult(data);
    toast.success("References imported", { description: describeImport(data) });
    onImported();
  };

  const fromFile = useMutation({
    mutationFn: (file: File) => importReferences(projectId, file),
    onSuccess: finish,
  });
  const fromZotero = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/projects/{project_id}/sources/import/zotero", {
          params: { path: { project_id: projectId } },
          body: {
            library_type: libraryType,
            library_id: libraryId.trim(),
            api_key: apiKey.trim() || null,
            collection_key: collection.trim().toUpperCase() || null,
            limit: Number(limit),
          },
        }),
      ),
    onSuccess: (data) => {
      setApiKey(""); // never kept longer than needed
      finish(data);
    },
  });
  const pending = fromFile.isPending || fromZotero.isPending;
  const error = mode === "file" ? fromFile.error : fromZotero.error;

  return (
    <>
      <Button variant="outline" onClick={() => setOpen(true)}>
        <BookMarkedIcon /> Import references
      </Button>
      <Dialog
        open={open}
        onOpenChange={(next) => {
          if (pending) return;
          setOpen(next);
          if (!next) {
            setResult(null);
            setApiKey("");
            fromFile.reset();
            fromZotero.reset();
          }
        }}
      >
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Import references</DialogTitle>
            <DialogDescription>
              Each reference with a link or DOI is fetched and saved in full, so agents can quote
              it. When that isn&apos;t possible (paywalls), its abstract is saved instead. Up to 50
              references at a time.
            </DialogDescription>
          </DialogHeader>

          <div role="tablist" className="flex gap-1 rounded-md bg-muted p-1 text-sm">
            {(
              [
                ["file", "From a file"],
                ["zotero", "From a Zotero library"],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                role="tab"
                type="button"
                aria-selected={mode === id}
                onClick={() => setMode(id)}
                className={cn(
                  "flex-1 rounded px-3 py-1.5 transition-colors",
                  mode === id ? "bg-background font-medium shadow-sm" : "text-muted-foreground",
                )}
              >
                {label}
              </button>
            ))}
          </div>

          {mode === "file" ? (
            <div className="space-y-2">
              <input
                ref={fileInput}
                type="file"
                className="sr-only"
                aria-label="Reference file"
                accept=".json,.bib,.bibtex,.ris,.txt,application/json"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  event.target.value = "";
                  if (file) fromFile.mutate(file);
                }}
              />
              <Button variant="outline" disabled={pending} onClick={() => fileInput.current?.click()}>
                {fromFile.isPending ? <Spinner /> : <FileUpIcon />}
                {fromFile.isPending ? "Importing…" : "Choose a file"}
              </Button>
              <FieldHint>
                In Zotero: select items or a collection, then File → Export (or right-click → Export
                Collection) as CSL JSON, BibTeX or RIS. Mendeley, EndNote and JabRef exports work
                too.
              </FieldHint>
            </div>
          ) : (
            <form
              className="space-y-3"
              onSubmit={(event) => {
                event.preventDefault();
                fromZotero.mutate();
              }}
            >
              <div className="grid gap-3 sm:grid-cols-[8rem_1fr]">
                <div className="space-y-1.5">
                  <Label htmlFor="zotero-type">Library</Label>
                  <Select
                    id="zotero-type"
                    value={libraryType}
                    onChange={(event) => setLibraryType(event.target.value as "user" | "group")}
                  >
                    <option value="user">My library</option>
                    <option value="group">Group</option>
                  </Select>
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="zotero-id">{libraryType === "user" ? "User ID" : "Group ID"}</Label>
                  <Input
                    id="zotero-id"
                    required
                    inputMode="numeric"
                    pattern="\d{1,12}"
                    value={libraryId}
                    onChange={(event) => setLibraryId(event.target.value)}
                  />
                </div>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="zotero-key">API key</Label>
                <Input
                  id="zotero-key"
                  type="password"
                  autoComplete="off"
                  value={apiKey}
                  onChange={(event) => setApiKey(event.target.value)}
                />
                <FieldHint>
                  Your user ID and a read-only key are at{" "}
                  <a
                    className="underline"
                    href="https://www.zotero.org/settings/keys"
                    target="_blank"
                    rel="noreferrer"
                  >
                    zotero.org/settings/keys
                  </a>
                  . Leave empty for a public library. The key is used once and not stored.
                </FieldHint>
              </div>
              <div className="grid gap-3 sm:grid-cols-[1fr_8rem]">
                <div className="space-y-1.5">
                  <Label htmlFor="zotero-collection">Collection key (optional)</Label>
                  <Input
                    id="zotero-collection"
                    placeholder="e.g. ABCD1234"
                    pattern="[A-Za-z0-9]{8}"
                    value={collection}
                    onChange={(event) => setCollection(event.target.value)}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="zotero-limit">Newest</Label>
                  <Select id="zotero-limit" value={limit} onChange={(event) => setLimit(event.target.value)}>
                    {["10", "25", "50"].map((n) => (
                      <option key={n} value={n}>
                        {n}
                      </option>
                    ))}
                  </Select>
                </div>
              </div>
              <Button type="submit" disabled={pending || !libraryId.trim()}>
                {fromZotero.isPending && <Spinner />} {fromZotero.isPending ? "Importing…" : "Import"}
              </Button>
            </form>
          )}

          {error && (
            <Callout tone="danger" title="The import failed">
              {describeError(error)}
            </Callout>
          )}

          {result && (
            <div className="space-y-2">
              <p className="text-sm">{describeImport(result)}</p>
              <ul className="max-h-56 divide-y overflow-y-auto rounded-md border text-sm">
                {result.items.map((item, index) => (
                  <li key={index} className="px-3 py-2">
                    <div className="flex items-start justify-between gap-3">
                      <span className="line-clamp-2">{item.title}</span>
                      <span
                        className={cn(
                          "shrink-0 text-xs",
                          item.status === "failed" ? "text-destructive" : "text-muted-foreground",
                        )}
                      >
                        {STATUS_LABELS[item.status] ?? item.status}
                      </span>
                    </div>
                    {item.message && item.status !== "added" && (
                      <p className="mt-0.5 text-xs text-muted-foreground">{item.message}</p>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}

          <DialogFooter>
            <Button variant="ghost" disabled={pending} onClick={() => setOpen(false)}>
              {result ? "Done" : "Cancel"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
