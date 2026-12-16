/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
// plane imports
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { ToggleSwitch } from "@plane/ui";
// components
import { SettingsControlItem } from "@/components/settings/control-item";
// local imports
import { disablePush, enablePush, pushStatus } from "./device";
import type { TPushStatus } from "./device";
import { PushService } from "./service";
import type { TPushApi, TPushConfig, TPushKinds, TPushSettings } from "./service";

const STATUS: Record<TPushStatus, string> = {
  unsupported: "This browser can't receive push. On iPhone, add Plane to the Home Screen and open it from there.",
  denied: "Notifications are blocked for this site. Allow them in the browser's site settings.",
  off: "Off on this device.",
  on: "On for this device.",
};

const KINDS: { key: keyof TPushKinds; title: string; description: string }[] = [
  {
    key: "needs_you",
    title: "Needs you",
    description:
      "Someone assigns you, mentions you, or comments on an item assigned to you, or a knowledge change waits on you.",
  },
  {
    key: "finished",
    title: "Finished",
    description: "An item you created or follow is moved to a completed or cancelled state.",
  },
  {
    key: "lead_finished",
    title: "Finished in projects I lead",
    description: "Any other item in a project you lead is moved to a completed or cancelled state.",
  },
];

const defaultApi = new PushService();

// Web Push for this device; hidden when the server has no push keys.
export function PushSettings({ api = defaultApi }: { api?: TPushApi }) {
  const [config, setConfig] = useState<TPushConfig | null>(null);
  const [settings, setSettings] = useState<TPushSettings | null>(null);
  const [status, setStatus] = useState<TPushStatus | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    const load = async () => {
      try {
        const next = await api.config();
        const [kinds, here] = next.enabled ? await Promise.all([api.settings(), pushStatus(api)]) : [null, null];
        if (!live) return;
        setConfig(next);
        setSettings(kinds);
        setStatus(here);
      } catch {
        if (live) setConfig({ enabled: false, public_key: null });
      }
    };
    void load();
    return () => {
      live = false;
    };
  }, [api]);

  if (!config?.enabled || !config.public_key || !settings || !status) return null;
  const publicKey = config.public_key;

  const toggleDevice = async () => {
    setBusy(true);
    try {
      setStatus(status === "on" ? await disablePush(api) : await enablePush(api, publicKey));
    } catch {
      setToast({ type: TOAST_TYPE.ERROR, title: "Couldn't change push on this device" });
    } finally {
      setBusy(false);
    }
  };

  const toggleKind = async (key: keyof TPushKinds, value: boolean) => {
    const before = settings;
    setSettings({ ...settings, [key]: value });
    try {
      setSettings(await api.updateSettings({ [key]: value }));
    } catch {
      setSettings(before);
      setToast({ type: TOAST_TYPE.ERROR, title: "Couldn't save the push setting" });
    }
  };

  const canToggle = status === "on" || status === "off";
  const kinds = KINDS.filter((kind) => kind.key !== "lead_finished" || settings.leads_projects);

  return (
    <div className="mt-8 flex flex-col gap-y-1" data-testid="push-settings">
      <SettingsControlItem
        title="Push on this device"
        description={STATUS[status]}
        control={
          canToggle && (
            <Button variant={status === "on" ? "secondary" : "primary"} size="sm" loading={busy} onClick={toggleDevice}>
              {status === "on" ? "Disable" : "Enable"}
            </Button>
          )
        }
      />
      {kinds.map((kind) => (
        <SettingsControlItem
          key={kind.key}
          title={kind.title}
          description={kind.description}
          control={
            <ToggleSwitch
              value={settings[kind.key]}
              onChange={(value) => toggleKind(kind.key, value)}
              size="sm"
              label={kind.title}
            />
          }
        />
      ))}
    </div>
  );
}
