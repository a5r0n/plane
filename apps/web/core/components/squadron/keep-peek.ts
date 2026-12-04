/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/** Marks an open squadron dialog so an item's peek stays open on clicks and Escape meant for it. */
export const KEEP_PEEK = "data-squadron-keep-peek";

/** True while a squadron dialog is open over the page; the peek then leaves closing to it. */
export const squadronDialogOpen = () => document.querySelector(`[${KEEP_PEEK}]`) !== null;
