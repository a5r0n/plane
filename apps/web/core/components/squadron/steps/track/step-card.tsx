/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { Button } from "@plane/propel/button";
import { cn } from "@plane/utils";
import { formatWhen, isWaiting, TONE_CLASSES } from "../helpers";
import { plainDetail } from "../plain";
import type { TStep, TStepAction, TStepTone } from "../types";
import { StepActor } from "./actor";
import { FinishForm } from "./finish-form";
import type { TActor, TOutcome } from "./types";

type Props = {
  step: TStep;
  actor?: TActor;
  tone: TStepTone;
  disabled?: boolean;
  menu?: React.ReactNode;
  blocks?: React.ReactNode;
  /** What the buttons do, in plain words. */
  effects?: string;
  onFinish: (status: TOutcome | "skipped", note?: string) => void;
  onRetry: () => void;
  onAction: (action: TStepAction, note?: string) => void;
  onStartNow: () => void;
};

type TFinishing = { outcome: TOutcome; action?: TStepAction };

/** The current step, open: its buttons (or Finish / Failed) and Skip, or Retry / Skip once failed. */
export function StepCard({
  step,
  actor,
  tone,
  disabled,
  menu,
  blocks,
  effects,
  onFinish,
  onRetry,
  onAction,
  onStartNow,
}: Props) {
  const [finishing, setFinishing] = useState<TFinishing | null>(null);
  const failed = step.status === "failed";
  const buttons = step.actions ?? [];
  const detail = plainDetail(step.detail);
  const press = (action: TStepAction) =>
    action.note ? setFinishing({ outcome: action.outcome, action }) : onAction(action);
  return (
    <div id={`step-card-${step.id}`} className={cn("flex flex-col gap-2 rounded-md border p-3", TONE_CLASSES[tone])}>
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="text-13 font-medium text-primary">{step.title}</div>
          {detail && <div className="mt-1 text-13 whitespace-pre-wrap text-secondary">{detail}</div>}
        </div>
        <StepActor actor={actor} showName />
        {menu}
      </div>
      {blocks}
      {failed && step.note && (
        <div className="rounded-sm bg-danger-subtle px-2 py-1 text-13 text-danger-primary">Failed: {step.note}</div>
      )}
      {step.not_before && isWaiting(step) && (
        <div className="flex items-center gap-2 text-12 text-tertiary">
          <span>Waiting until {formatWhen(step.not_before)}</span>
          {!disabled && (
            <Button variant="link" size="sm" onClick={onStartNow}>
              Start now
            </Button>
          )}
        </div>
      )}
      {!disabled &&
        (finishing ? (
          <FinishForm
            outcome={finishing.outcome}
            label={finishing.action?.label}
            onCancel={() => setFinishing(null)}
            onSubmit={(note) => {
              setFinishing(null);
              if (finishing.action) onAction(finishing.action, note);
              else onFinish(finishing.outcome, note);
            }}
          />
        ) : (
          <div className="flex flex-wrap gap-2">
            {failed ? (
              <Button size="lg" onClick={onRetry}>
                Retry
              </Button>
            ) : buttons.length > 0 ? (
              buttons.map((action) => (
                <Button
                  key={action.label}
                  size="lg"
                  variant={action.outcome === "failed" ? "error-outline" : "primary"}
                  onClick={() => press(action)}
                >
                  {action.label}
                </Button>
              ))
            ) : (
              <>
                <Button size="lg" onClick={() => setFinishing({ outcome: "done" })}>
                  Finish
                </Button>
                <Button size="lg" variant="error-outline" onClick={() => setFinishing({ outcome: "failed" })}>
                  Failed
                </Button>
              </>
            )}
            <Button size="lg" variant="ghost" onClick={() => onFinish("skipped")}>
              Skip
            </Button>
          </div>
        ))}
      {effects && !failed && <div className="text-12 break-words text-tertiary">{effects}</div>}
    </div>
  );
}
