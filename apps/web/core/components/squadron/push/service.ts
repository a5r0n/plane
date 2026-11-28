/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { API_BASE_URL } from "@plane/constants";
// services
import { APIService } from "@/services/api.service";

export type TPushConfig = { enabled: boolean; public_key: string | null };
export type TPushKinds = { needs_you: boolean; finished: boolean; lead_finished: boolean };
export type TPushSettings = TPushKinds & { leads_projects: boolean };
export type TPushSubscription = { endpoint: string; keys: { p256dh: string; auth: string } };

export type TPushApi = {
  config(): Promise<TPushConfig>;
  endpoints(): Promise<string[]>;
  subscribe(subscription: TPushSubscription): Promise<void>;
  unsubscribe(endpoint: string): Promise<void>;
  settings(): Promise<TPushSettings>;
  updateSettings(data: Partial<TPushKinds>): Promise<TPushSettings>;
};

const BASE = "/api/users/me/push/";

// Session routes from plane/ext.
export class PushService extends APIService implements TPushApi {
  constructor() {
    super(API_BASE_URL);
  }

  private unwrap<T>(request: Promise<{ data: T }>): Promise<T> {
    return request
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  config() {
    return this.unwrap<TPushConfig>(this.get(`${BASE}config/`));
  }

  endpoints() {
    return this.unwrap<{ endpoints: string[] }>(this.get(`${BASE}subscriptions/`)).then((data) => data.endpoints);
  }

  subscribe(subscription: TPushSubscription) {
    return this.unwrap<void>(this.post(`${BASE}subscriptions/`, subscription));
  }

  unsubscribe(endpoint: string) {
    return this.unwrap<void>(this.delete(`${BASE}subscriptions/`, { endpoint }));
  }

  settings() {
    return this.unwrap<TPushSettings>(this.get(`${BASE}settings/`));
  }

  updateSettings(data: Partial<TPushKinds>) {
    return this.unwrap<TPushSettings>(this.patch(`${BASE}settings/`, data));
  }
}
