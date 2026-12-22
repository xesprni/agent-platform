/** Topic 与路由一次保存；未知写入按原请求号或双 CAS 只读核验，禁止重复提交。 */
import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import { reloadConfirmedState } from "../../hooks/useRequest";
import { triggerApi } from "./api";
import { sameMessageSchema } from "./triggerForm";
import type { KafkaTrigger } from "./types";
import type {
  CreateDirectTopic,
  UpdateDirectTopic,
  DirectTopicResult,
} from "./directTopicContracts";

type SaveCommand = CreateDirectTopic | UpdateDirectTopic;
interface SaveSession {
  body: SaveCommand;
  unknown: boolean;
  savedId?: string;
}
export function useDirectTopicSave(editing?: KafkaTrigger) {
  const [pending, setPending] = useState(false),
    [error, setError] = useState("");
  const [submitted, setSubmitted] = useState(false),
    [unknown, setUnknown] = useState(false);
  const [completed, setCompleted] = useState<string>();
  const session = useRef<SaveSession>(),
    locked = useRef(false),
    active = useRef(true);
  const operationId = useRef(crypto.randomUUID());
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  const confirm = (result: DirectTopicResult, body: SaveCommand): string => {
    const source = result.source;
    const routes = "routes" in body ? body.routes : [body.route];
    const valid =
      source.topic === body.topic &&
      source.consumer_group === body.consumer_group &&
      sameMessageSchema(source.bootstrap_servers, [
        ...new Set(body.connection.bootstrap_servers),
      ]) &&
      source.security_protocol === body.connection.security_protocol &&
      source.sasl_mechanism === body.connection.sasl_mechanism &&
      (!body.connection.credential || source.authentication_configured) &&
      (!("initial_position" in body) ||
        source.initial_position === body.initial_position) &&
      routes.every((route) =>
        result.routes.some(
          (item) =>
            item.name === route.name &&
            item.policy_id === route.policy_id &&
            sameMessageSchema(item.routing_rule, route.routing_rule) &&
            sameMessageSchema(item.message_schema, body.message_schema) &&
            ("expected_route_revision" in body
              ? item.id === editing?.id &&
                item.revision === body.expected_route_revision + 1
              : item.enabled === body.enabled),
        ),
      );
    const first = result.routes.find((item) =>
      editing ? item.id === editing.id : item.policy_id === routes[0].policy_id,
    );
    if (!valid || !first)
      throw new Error("保存结果尚未确认，请保留原请求核验配置。");
    return first.id;
  };
  const save = async (body: SaveCommand) => {
    if (locked.current || !active.current) return;
    locked.current = true;
    setPending(true);
    setError("");
    const current = session.current ?? { body, unknown: false };
    session.current = current;
    try {
      if (!current.savedId) {
        if (current.unknown) {
          let result: DirectTopicResult;
          if (editing) {
            const route = await triggerApi.get(editing.id);
            const source = await triggerApi.topicSource(route.subscription_id);
            result = { source, routes: [route] };
          } else
            result = await triggerApi.directTopicOperation(
              current.body.operation_id,
            );
          current.savedId = confirm(result, current.body);
        } else {
          try {
            const result =
              "expected_route_revision" in current.body
                ? await triggerApi.updateDirectTopic(editing!.id, current.body)
                : await triggerApi.createDirectTopic(current.body);
            current.savedId = confirm(result, current.body);
          } catch (cause) {
            if (cause instanceof ApiError && cause.status < 500)
              session.current = undefined;
            else {
              current.unknown = true;
              if (active.current) setUnknown(true);
            }
            throw cause;
          }
        }
      }
      if (!active.current) return;
      setSubmitted(true);
      await reloadConfirmedState(async () => {
        await triggerApi.get(current.savedId!);
      });
      if (active.current) setCompleted(current.savedId);
    } catch (cause) {
      if (active.current)
        setError(
          `${errorMessage(cause)}${current.unknown ? " 本次保存结果未知，只核验，不会重复写入。" : ""}`,
        );
    } finally {
      locked.current = false;
      if (active.current) setPending(false);
    }
  };
  return {
    save,
    pending,
    submitted,
    unknown,
    completed,
    error,
    operationId: operationId.current,
  };
}
