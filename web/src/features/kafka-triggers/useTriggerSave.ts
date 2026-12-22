/** 写入回执与权威读取分开；网络结果未知时只核验，不盲目重新创建或覆盖。 */
import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import { useToast } from "../../components/ui";
import { reloadConfirmedState } from "../../hooks/useRequest";
import { sameMessageSchema } from "./triggerForm";
import { triggerApi } from "./api";
import type {
  CreateKafkaTriggerRequest,
  KafkaTrigger,
  UpdateKafkaTriggerRequest,
} from "./types";

type SaveBody = CreateKafkaTriggerRequest | UpdateKafkaTriggerRequest;
interface SaveSession {
  body: SaveBody;
  extraRoutes: CreateKafkaTriggerRequest[];
  saved?: KafkaTrigger;
  unknown: boolean;
}
export function useTriggerSave(editing?: KafkaTrigger) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const [completed, setCompleted] = useState<string>();
  const session = useRef<SaveSession>();
  const locked = useRef(false);
  const active = useRef(true);
  const toast = useToast();
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  const save = async (
    body: SaveBody,
    extraRoutes: CreateKafkaTriggerRequest[] = [],
  ) => {
    if (locked.current || !active.current) return;
    locked.current = true;
    setPending(true);
    setError("");
    try {
      const current = session.current ?? { body, extraRoutes, unknown: false };
      session.current = current;
      if (!current.saved && current.unknown) {
        const candidates = editing
          ? [await triggerApi.get(editing.id)]
          : (
              await triggerApi.list(
                new URLSearchParams({
                  connection_id: current.body.connection_id ?? "",
                  topic: current.body.topic ?? "",
                  ...(current.extraRoutes.length
                    ? {}
                    : { policy_id: current.body.policy_id ?? "" }),
                  limit: current.extraRoutes.length ? "100" : "2",
                  offset: "0",
                }),
              )
            ).items;
        const match = candidates.find(
          (item) =>
            item.name === current.body.name &&
            item.connection_id === current.body.connection_id &&
            item.connection_revision === current.body.connection_revision &&
            item.topic === current.body.topic &&
            item.policy_id === current.body.policy_id &&
            sameMessageSchema(item.routing_rule, current.body.routing_rule) &&
            sameMessageSchema(
              item.message_schema,
              current.body.message_schema,
            ) &&
            (!("enabled" in current.body) ||
              item.enabled === current.body.enabled) &&
            (!current.body.initial_position ||
              item.initial_position === current.body.initial_position) &&
            (!editing || item.revision > editing.revision),
        );
        const allExtraConfirmed = current.extraRoutes.every((route) =>
          candidates.some(
            (item) =>
              item.name === route.name &&
              item.policy_id === route.policy_id &&
              item.connection_id === route.connection_id &&
              item.connection_revision === route.connection_revision &&
              item.topic === route.topic &&
              item.enabled === route.enabled &&
              sameMessageSchema(item.routing_rule, route.routing_rule) &&
              sameMessageSchema(item.message_schema, route.message_schema) &&
              (!route.initial_position ||
                item.initial_position === route.initial_position),
          ),
        );
        if (!match || !allExtraConfirmed)
          throw new Error(
            "保存结果仍未确认。请核对触发器目录，本次只读取状态，不会再次提交。",
          );
        current.saved = match;
      }
      if (!current.saved) {
        try {
          if ("expected_revision" in current.body) {
            if (!editing) throw new Error("触发器编辑上下文已失效。");
            current.saved = await triggerApi.update(editing.id, current.body);
          } else if (current.extraRoutes.length) {
            const response = await triggerApi.createTopicRoutes([
              current.body,
              ...current.extraRoutes,
            ]);
            current.saved = response.items.find(
              (item) => item.policy_id === current.body.policy_id,
            );
            if (!current.saved)
              throw new Error("Topic 配置回执缺少首条路由，请核验保存结果。");
          } else current.saved = await triggerApi.create(current.body);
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
      if (!active.current) return;
      setSubmitted(true);
      const id = current.saved.id;
      await reloadConfirmedState(async () => {
        await triggerApi.get(id);
      });
      if (active.current) {
        toast.notify("触发器配置已保存");
        setCompleted(id);
      }
    } catch (cause) {
      if (active.current)
        setError(
          `${errorMessage(cause)}${session.current?.unknown ? " 本次保存结果未知，请核验状态；不会重复写入。" : ""}`,
        );
    } finally {
      locked.current = false;
      if (active.current) setPending(false);
    }
  };
  return { pending, error, submitted, unknown, completed, save };
}
