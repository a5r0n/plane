/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { SpecPanel } from "./spec/panel";
import { StepsPanel } from "./steps/panel";

type Props = { workspaceSlug: string; projectId: string; issueId: string; disabled: boolean };

/** What the fork adds above an item's widgets: its spec, then its steps. */
export function ItemPanels({ workspaceSlug, projectId, issueId, disabled }: Props) {
  return (
    <>
      <SpecPanel workspaceSlug={workspaceSlug} projectId={projectId} issueId={issueId} />
      <StepsPanel workspaceSlug={workspaceSlug} projectId={projectId} issueId={issueId} disabled={disabled} />
    </>
  );
}
