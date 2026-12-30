/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { BookOpen } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useTranslation } from "@plane/i18n";
import { Breadcrumbs, Header } from "@plane/ui";
import { CommonProjectBreadcrumbs } from "@/components/breadcrumbs/common";
import { BreadcrumbLink } from "@/components/common/breadcrumb-link";
import { inboxPath } from "./addresses";

/** The header of all three pages; `inbox` on the inbox itself. */
export const KnowledgeHeader = observer(function KnowledgeHeader({ inbox = false }: { inbox?: boolean }) {
  const { t } = useTranslation();
  const { workspaceSlug = "", projectId } = useParams();
  const icon = <BookOpen className="size-4 text-tertiary" />;
  return (
    <Header>
      <Header.LeftItem>
        <Breadcrumbs className="flex-grow-0">
          {projectId && <CommonProjectBreadcrumbs workspaceSlug={workspaceSlug} projectId={projectId} />}
          <Breadcrumbs.Item
            component={<BreadcrumbLink label={t("sidebar.knowledge")} icon={icon} isLast={!inbox} />}
            isLast={!inbox}
          />
          {inbox && <Breadcrumbs.Item component={<BreadcrumbLink label={t("sidebar.inbox")} isLast />} isLast />}
        </Breadcrumbs>
      </Header.LeftItem>
      {!inbox && (
        <Header.RightItem>
          <Link
            href={inboxPath(workspaceSlug)}
            className="text-13 text-link-primary max-md:-my-1 max-md:flex max-md:h-11 max-md:min-w-11 max-md:items-center max-md:justify-end"
          >
            {t("sidebar.inbox")}
          </Link>
        </Header.RightItem>
      )}
    </Header>
  );
});
