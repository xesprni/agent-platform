import {
  directTopicResultSchema,
  topicSourceSchema,
  type CreateDirectTopic,
  type UpdateDirectTopic,
} from "./directTopicContracts";
/** 触发器请求统一在功能边界校验，调用方不拼接无类型响应。 */
import {
  routesPreviewSchema,
  type PreviewRoutesCommand,
} from "./routingContracts";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  kafkaTriggerSchema,
  kafkaSubscriptionSchema,
  triggerRevisionSchema,
  type CreateKafkaTriggerRequest,
  type UpdateKafkaTriggerRequest,
  type SetKafkaTriggerEnabledRequest,
  type UpdateKafkaSubscriptionRequest,
} from "./types";

const triggerPath = (id: string) => `/kafka/triggers/${encodeURIComponent(id)}`;
export const triggerApi = {
  topicSource: (id: string, signal?: AbortSignal) =>
    api.request(
      `/kafka/subscriptions/${encodeURIComponent(id)}/connection`,
      topicSourceSchema,
      { signal },
    ),
  createDirectTopic: (body: CreateDirectTopic) =>
    api.request("/kafka/direct-topics", directTopicResultSchema, {
      method: "POST",
      body,
    }),
  updateDirectTopic: (id: string, body: UpdateDirectTopic) =>
    api.request(
      `/kafka/direct-topics/routes/${encodeURIComponent(id)}`,
      directTopicResultSchema,
      { method: "PATCH", body },
    ),
  directTopicOperation: (id: string) =>
    api.request(
      `/kafka/direct-topics/operations/${encodeURIComponent(id)}`,
      directTopicResultSchema,
    ),
  createTopicRoutes: (routes: CreateKafkaTriggerRequest[]) =>
    api.request("/kafka/topic-routes", listSchema(kafkaTriggerSchema), {
      method: "POST",
      body: { routes },
    }),
  previewRoutes: (body: PreviewRoutesCommand, signal?: AbortSignal) =>
    api.request("/kafka/routing-preview", routesPreviewSchema, {
      method: "POST",
      body,
      signal,
    }),
  list: (params: URLSearchParams, signal?: AbortSignal) =>
    api.request(`/kafka/triggers?${params}`, listSchema(kafkaTriggerSchema), {
      signal,
    }),
  get: (id: string, signal?: AbortSignal) =>
    api.request(
      triggerPath(id),
      kafkaTriggerSchema.refine((item) => item.id === id, "触发器身份不一致"),
      { signal },
    ),
  create: (body: CreateKafkaTriggerRequest) =>
    api.request("/kafka/triggers", kafkaTriggerSchema, {
      method: "POST",
      body,
    }),
  update: (id: string, body: UpdateKafkaTriggerRequest) =>
    api.request(
      triggerPath(id),
      kafkaTriggerSchema.refine(
        (item) => item.id === id,
        "触发器回执身份不一致",
      ),
      { method: "PATCH", body },
    ),
  setEnabled: (id: string, body: SetKafkaTriggerEnabledRequest) =>
    api.request(
      `${triggerPath(id)}/enabled`,
      kafkaTriggerSchema.refine(
        (item) => item.id === id,
        "触发器启停回执身份不一致",
      ),
      { method: "POST", body },
    ),
  subscriptions: (params: URLSearchParams, signal?: AbortSignal) =>
    api.request(
      `/kafka/subscriptions?${params}`,
      listSchema(kafkaSubscriptionSchema),
      { signal },
    ),
  reviseSubscription: (id: string, body: UpdateKafkaSubscriptionRequest) =>
    api.request(
      `/kafka/subscriptions/${encodeURIComponent(id)}`,
      kafkaSubscriptionSchema.refine(
        (item) => item.id === id,
        "订阅回执身份不一致",
      ),
      { method: "PATCH", body },
    ),
  revisions: (id: string, params: URLSearchParams, signal?: AbortSignal) =>
    api.request(
      `${triggerPath(id)}/revisions?${params}`,
      listSchema(triggerRevisionSchema),
      { signal },
    ),
};
