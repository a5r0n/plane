/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import { observer } from "mobx-react";
import { LayoutTemplate } from "lucide-react";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { EModalPosition, EModalWidth, ModalCore } from "@plane/ui";
// components
import { IssueDetailWidgetButton } from "@/components/issues/issue-detail-widgets/widget-button";
// hooks
import { useMember } from "@/hooks/store/use-member";
// local imports
import { drivingLines, roleLabel } from "./helpers";
import type { TStepTemplate } from "./types";
import { useSteps } from "./use-steps";

type Ref = { workspaceSlug: string; projectId: string; issueId: string };

/** Marks the open dialog so an item's peek stays open on clicks and Escape meant for it. */
const KEEP_PEEK = "data-squadron-keep-peek";

/** True while a squadron dialog is open over the page; the peek then leaves closing to it. */
export const squadronDialogOpen = () => document.querySelector(`[${KEEP_PEEK}]`) !== null;

type ModalProps = Ref & { isOpen: boolean; onClose: () => void };

/** Pick one of the project's templates, see its steps, and copy them onto the end of the path. */
export const ApplyTemplateModal = observer(function ApplyTemplateModal(props: ModalProps) {
  const { workspaceSlug, projectId, issueId, isOpen, onClose } = props;
  const store = useSteps();
  const { getUserDetails } = useMember();
  const templates = store.templates(projectId) ?? [];
  const [chosenId, setChosenId] = useState<string | undefined>();
  const [applying, setApplying] = useState(false);
  const chosen: TStepTemplate | undefined = templates.find((t) => t.id === chosenId) ?? templates[0];

  const actorName = (actor: string | null) =>
    roleLabel(actor) ?? (actor ? (getUserDetails(actor)?.display_name ?? "A member") : "Anyone");

  const apply = async () => {
    if (!chosen) return;
    setApplying(true);
    try {
      await store.applyTemplate({ slug: workspaceSlug, projectId, issueId }, chosen.id);
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: `Applied ${chosen.name}`,
        message: `${chosen.steps.length} steps added`,
      });
      onClose();
    } catch (error) {
      const body = error as { error?: string; detail?: string } | undefined;
      setToast({
        type: TOAST_TYPE.ERROR,
        title: "Template not applied",
        message:
          body?.error ?? body?.detail ?? "A step in it no longer fits this project. Check its states and members.",
      });
    } finally {
      setApplying(false);
    }
  };

  return (
    <ModalCore isOpen={isOpen} handleClose={onClose} position={EModalPosition.CENTER} width={EModalWidth.XXL}>
      <div className="flex flex-col gap-4 p-5" {...{ [KEEP_PEEK]: "" }}>
        <h3 className="text-16 font-medium text-primary">Apply a step template</h3>
        {templates.length === 0 ? (
          <p className="text-13 text-secondary">This project has no step templates yet.</p>
        ) : (
          <div className="flex min-h-48 flex-col gap-4 md:flex-row">
            <ul className="flex flex-shrink-0 flex-col gap-1 md:w-48" aria-label="Templates">
              {templates.map((template) => (
                <li key={template.id}>
                  <button
                    type="button"
                    aria-pressed={template.id === chosen?.id}
                    onClick={() => setChosenId(template.id)}
                    className={`w-full truncate rounded-sm px-2 py-1.5 text-left text-13 ${
                      template.id === chosen?.id
                        ? "bg-layer-1 font-medium text-primary"
                        : "text-secondary hover:bg-layer-1"
                    }`}
                  >
                    {template.name}
                  </button>
                </li>
              ))}
            </ul>
            {chosen && (
              <div className="flex min-w-0 flex-1 flex-col gap-2">
                {chosen.description && <p className="text-13 text-secondary">{chosen.description}</p>}
                <ol className="flex max-h-80 flex-col gap-2 overflow-y-auto" aria-label="Template steps">
                  {chosen.steps.map((step, index) => (
                    // oxlint-disable-next-line no-array-index-key -- template steps have no ids and never move here
                    <li key={index} className="rounded-sm border border-subtle px-3 py-2">
                      <div className="flex items-baseline justify-between gap-2">
                        <span className="truncate text-13 font-medium text-primary">
                          {index + 1}. {step.title}
                        </span>
                        <span className="flex-shrink-0 text-12 text-tertiary">{actorName(step.actor)}</span>
                      </div>
                      {drivingLines(step.detail).map((line) => (
                        <code key={line} className="block truncate text-12 text-tertiary">
                          {line}
                        </code>
                      ))}
                    </li>
                  ))}
                </ol>
              </div>
            )}
          </div>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" size="lg" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" size="lg" onClick={() => void apply()} disabled={!chosen || applying}>
            {applying ? "Applying" : "Apply to the end of the path"}
          </Button>
        </div>
      </div>
    </ModalCore>
  );
});

/** The project's templates, fetched again on mount and whenever `open` turns true; a failed load keeps the last list. */
const useTemplates = (workspaceSlug: string, projectId: string, open: boolean) => {
  const store = useSteps();
  useEffect(() => {
    store.fetchTemplates(workspaceSlug, projectId).catch(() => undefined);
  }, [store, workspaceSlug, projectId, open]);
  return store.templates(projectId) ?? [];
};

/** "Apply template" beside "Add steps"; hidden while the project has no templates. */
export const ApplyTemplateButton = observer(function ApplyTemplateButton(props: Ref & { disabled: boolean }) {
  const { workspaceSlug, projectId, issueId, disabled } = props;
  const [open, setOpen] = useState(false);
  const templates = useTemplates(workspaceSlug, projectId, open);
  if (templates.length === 0) return null;
  return (
    <>
      <button type="button" disabled={disabled} onClick={() => setOpen(true)}>
        <IssueDetailWidgetButton
          title="Apply template"
          icon={<LayoutTemplate className="h-3.5 w-3.5 flex-shrink-0" strokeWidth={2} />}
          disabled={disabled}
        />
      </button>
      <ApplyTemplateModal
        workspaceSlug={workspaceSlug}
        projectId={projectId}
        issueId={issueId}
        isOpen={open}
        onClose={() => setOpen(false)}
      />
    </>
  );
});

/** The same, as a quiet link under the path in the steps panel. */
export const ApplyTemplateLink = observer(function ApplyTemplateLink(props: Ref) {
  const { workspaceSlug, projectId, issueId } = props;
  const [open, setOpen] = useState(false);
  const templates = useTemplates(workspaceSlug, projectId, open);
  if (templates.length === 0) return null;
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="flex items-center gap-1 text-12 text-tertiary hover:text-secondary"
      >
        <LayoutTemplate className="h-3 w-3" strokeWidth={2} />
        Apply template
      </button>
      <ApplyTemplateModal
        workspaceSlug={workspaceSlug}
        projectId={projectId}
        issueId={issueId}
        isOpen={open}
        onClose={() => setOpen(false)}
      />
    </>
  );
});
