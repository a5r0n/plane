/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Outlet } from "react-router";
import { AppHeader } from "@/components/core/app-header";
import { ContentWrapper } from "@/components/core/content-wrapper";
import { KnowledgeHeader } from "@/components/squadron/knowledge/header";

export default function KnowledgeInboxLayout() {
  return (
    <>
      <AppHeader header={<KnowledgeHeader inbox />} />
      <ContentWrapper>
        <Outlet />
      </ContentWrapper>
    </>
  );
}
