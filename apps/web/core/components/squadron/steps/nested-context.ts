/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { createContext } from "react";

/** True under a step row: the activity block renders as an indented line with no tile or time. */
export const NestedActivity = createContext(false);
