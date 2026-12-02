/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TBlockRow } from "../types";

export const ITEM = { id: "i2", project_id: "p1", sequence_id: 2, name: "Release it" };
export const BUILD = { id: "s1", title: "Build" };
export const RELEASE = { id: "s9", title: "Release" };

export const row = (over: Partial<TBlockRow> = {}): TBlockRow => ({
  ...ITEM,
  relation_type: "blocked_by",
  step: BUILD,
  related_step: RELEASE,
  open: true,
  ...over,
});

/** A whole-item row as the list returns it, with the step keys set to null. */
export const wholeRow = (id = "i3") => ({
  ...ITEM,
  id,
  relation_type: "blocked_by",
  step: null,
  related_step: null,
  open: true,
});
