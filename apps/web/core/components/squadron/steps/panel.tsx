/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import { observer } from "mobx-react";
import { ListChecks } from "lucide-react";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { CircularProgressIndicator, Collapsible, CollapsibleButton } from "@plane/ui";
import { getFileURL } from "@plane/utils";
// components
import { MemberDropdown } from "@/components/dropdowns/member/dropdown";
import { IssueDetailWidgetButton } from "@/components/issues/issue-detail-widgets/widget-button";
// hooks
import { useMember } from "@/hooks/store/use-member";
import { useUser } from "@/hooks/store/user";
// local imports
import { toastNotSaved } from "../blocks/helpers";
import { useBlocks } from "../blocks/use-blocks";
import { WaitOnModal } from "../blocks/wait-on-modal";
import { ApplyTemplateButton, ApplyTemplateLink } from "./apply-template";
import { summarize } from "./helpers";
import { Track } from "./track/track";
import type { TActor, TStepHandlers } from "./track/types";
import type { TStepInput } from "./types";
import { useSteps } from "./use-steps";
import { YourTurnBar } from "./your-turn-bar";

type Props = { workspaceSlug: string; projectId: string; issueId: string; disabled: boolean };

const useNarrow = () => {
  const query = "(max-width: 767px)"; // below Tailwind's md
  const [narrow, setNarrow] = useState(() => typeof window !== "undefined" && window.matchMedia(query).matches);
  useEffect(() => {
    const media = window.matchMedia(query);
    const onChange = () => setNarrow(media.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);
  return narrow;
};

/** The item's path under the description; an item with no steps shows nothing. */
export const StepsPanel = observer(function StepsPanel({ workspaceSlug, projectId, issueId, disabled }: Props) {
  const store = useSteps();
  const { getUserDetails } = useMember();
  const { data: viewer } = useUser();
  const narrow = useNarrow();
  const [isOpen, setOpen] = useState(true);
  const blocks = useBlocks();
  // the step whose "Waits on…" picker is open
  const [waitingId, setWaitingId] = useState<string | null>(null);
  const ref = { slug: workspaceSlug, projectId, issueId };

  useEffect(() => {
    store.fetch({ slug: workspaceSlug, projectId, issueId }).catch(() => undefined);
  }, [store, workspaceSlug, projectId, issueId]);

  const steps = store.steps(issueId);
  const adding = !!store.adding[issueId];
  if (!steps || (steps.length === 0 && !adding)) return null;

  const report = (promise: Promise<unknown>) =>
    promise.catch((error: { error?: string; detail?: string; action?: string[]; note?: string[] } | undefined) =>
      setToast({
        type: TOAST_TYPE.ERROR,
        title: "Step not saved",
        message:
          error?.error ??
          error?.detail ??
          error?.action?.[0] ??
          error?.note?.[0] ??
          "Something went wrong. Please try again.",
      })
    );
  const handlers: TStepHandlers = {
    add: (data: TStepInput, position: number) => report(store.add(ref, data, position)),
    update: (stepId, data) => report(store.update(ref, stepId, data)),
    remove: (stepId) => report(store.remove(ref, stepId)),
    reorder: (next) => report(store.reorder(ref, next)),
    press: (stepId, action, note) => report(store.press(ref, stepId, action, note)),
    waitOn: (stepId) => setWaitingId(stepId),
  };
  const actorOf = (id: string | null): TActor | undefined => {
    const user = id ? getUserDetails(id) : undefined;
    if (!user) return undefined;
    return { id: user.id, name: user.display_name, avatarUrl: getFileURL(user.avatar_url ?? ""), isBot: !!user.is_bot };
  };

  const waiting = steps.find((step) => step.id === waitingId);
  const summary = summarize(steps);
  const current = steps.find((step) => step.id === summary?.current?.id);
  const percentage = summary ? (summary.done / summary.total) * 100 : 0;

  return (
    <>
      <Collapsible
        isOpen={isOpen}
        onToggle={() => setOpen(!isOpen)}
        buttonClassName="w-full"
        title={
          <CollapsibleButton
            isOpen={isOpen}
            title="Steps"
            indicatorElement={
              summary && (
                <div
                  className="flex max-w-[55vw] min-w-0 items-center gap-1.5 text-13 text-tertiary"
                  title="Done and skipped steps count as done"
                >
                  <CircularProgressIndicator size={18} percentage={percentage} strokeWidth={3} />
                  <span className="truncate">
                    {summary.done}/{summary.total} done{current ? ` · next: ${current.title}` : ""}
                  </span>
                </div>
              )
            }
          />
        }
      >
        <div className="py-2">
          <Track
            steps={steps}
            viewerId={viewer?.id}
            actorOf={actorOf}
            disabled={disabled}
            narrow={narrow}
            adding={adding}
            onAddingDone={() => store.setAdding(issueId, false)}
            handlers={handlers}
            workspaceSlug={workspaceSlug}
            renderActorPicker={(value, onChange) => (
              <MemberDropdown
                value={value}
                onChange={(actor: string | null) => onChange(actor)}
                multiple={false}
                projectId={projectId}
                buttonVariant="border-with-text"
                placeholder="Actor"
              />
            )}
          />
          {!disabled && (
            <div className="mt-2">
              <ApplyTemplateLink workspaceSlug={workspaceSlug} projectId={projectId} issueId={issueId} />
            </div>
          )}
        </div>
      </Collapsible>
      {waiting && (
        <WaitOnModal
          workspaceSlug={workspaceSlug}
          projectId={projectId}
          issueId={issueId}
          stepTitle={waiting.title}
          onClose={() => setWaitingId(null)}
          onPick={(target, relatedStepId) =>
            blocks
              .waitOn(ref, waiting.id, target.id, relatedStepId)
              .then(() => setWaitingId(null))
              .catch((error: unknown) => toastNotSaved("Block not saved", error))
          }
        />
      )}
      {/* hidden under the picker: the fixed bar would cover its footer on a phone */}
      {!disabled && !waiting && current && current.actor === viewer?.id && (
        <YourTurnBar
          step={current}
          onFinish={(status, note) => void handlers.update(current.id, note ? { status, note } : { status })}
          onRetry={() => void handlers.update(current.id, { status: "pending", note: "" })}
          onAction={(action, note) => void handlers.press(current.id, action, note)}
        />
      )}
    </>
  );
});

/** "Add steps" in the widget buttons row: opens the panel with an editor; "Apply template" beside it. */
export const AddStepsButton = observer(function AddStepsButton({
  workspaceSlug,
  projectId,
  issueId,
  disabled,
}: {
  workspaceSlug: string;
  projectId: string;
  issueId: string;
  disabled: boolean;
}) {
  const store = useSteps();
  const hasSteps = (store.steps(issueId)?.length ?? 0) > 0;
  return (
    <>
      <button type="button" disabled={disabled} onClick={() => store.setAdding(issueId, true)}>
        <IssueDetailWidgetButton
          title="Add steps"
          icon={<ListChecks className="h-3.5 w-3.5 flex-shrink-0" strokeWidth={2} />}
          disabled={disabled}
        />
      </button>
      {!hasSteps && (
        <ApplyTemplateButton
          workspaceSlug={workspaceSlug}
          projectId={projectId}
          issueId={issueId}
          disabled={disabled}
        />
      )}
    </>
  );
});
