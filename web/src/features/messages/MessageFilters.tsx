/** 所有筛选始终可见；策略/状态即时应用，来源与本地时间范围确认后写入URL。 */
import { useState, type FormEvent } from "react";
import {
  Button,
  Checkbox,
  DateTimeRangePicker,
  Field,
  Input,
  Select,
} from "../../components/ui";
import { PolicyFilter } from "../../components/PolicyFilter";
import { kafkaTriggerConstraints } from "../../api/generated/kafkaTriggerConstraints";
import { browserTimeZone } from "../../components/date-time/localDateTime";
import { MessagePresentation } from "./contracts";
import {
  resolveMessageTimeRange,
  validateMessageTimeRange,
  messageTimeQueryError,
  readMessageTimeFilter,
} from "./messageFilterTime";

interface MessageFiltersProps {
  search: URLSearchParams;
  onChange: (next: URLSearchParams) => void;
}
export function MessageFilters({ search, onChange }: MessageFiltersProps) {
  const originalFrom = readMessageTimeFilter(
    search.get("created_from"),
    "接收开始时间",
  );
  const originalTo = readMessageTimeFilter(
    search.get("created_to"),
    "接收结束时间",
  );
  const [source, setSource] = useState(search.get("source_id") ?? "");
  const [topic, setTopic] = useState(search.get("topic") ?? "");
  const [from, setFrom] = useState(originalFrom.local);
  const [to, setTo] = useState(originalTo.local);
  const [rangeError, setRangeError] = useState(messageTimeQueryError(search));
  const rangeOrigin = { start: originalFrom, end: originalTo };
  const applied =
    Boolean(search.get("source_id")) ||
    Boolean(search.get("topic")) ||
    Boolean(originalFrom.raw || originalTo.raw);
  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(search);
    next.delete("page");
    if (value) next.set(key, value);
    else next.delete(key);
    if (key === "policy_id") next.delete("unclassified");
    if (key === "unclassified") next.delete("policy_id");
    onChange(next);
  };
  const applyRange = (event: FormEvent<HTMLFormElement>) => {
    if (event.target !== event.currentTarget) return;
    event.preventDefault();
    let nextFrom = "",
      nextTo = "";
    try {
      const nextRange = resolveMessageTimeRange(
        { start: from, end: to },
        rangeOrigin,
      );
      nextFrom = nextRange.start;
      nextTo = nextRange.end;
    } catch (cause) {
      setRangeError(
        cause instanceof Error ? cause.message : "接收时间范围无效。",
      );
      return;
    }
    setRangeError("");
    const next = new URLSearchParams(search);
    next.delete("page");
    for (const [key, value] of [
      ["source_id", source.trim()],
      ["topic", topic.trim()],
      ["created_from", nextFrom],
      ["created_to", nextTo],
    ]) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    onChange(next);
  };
  const resetRange = () => {
    setSource("");
    setTopic("");
    setFrom("");
    setTo("");
    setRangeError("");
    const next = new URLSearchParams(search);
    ["source_id", "topic", "created_from", "created_to", "page"].forEach(
      (key) => next.delete(key),
    );
    onChange(next);
  };
  return (
    <form
      className="toolbar message-filters list-filters"
      noValidate
      onSubmit={applyRange}
    >
      <div className="message-filter-policy">
        <PolicyFilter
          value={search.get("policy_id") ?? ""}
          onChange={(value) => setFilter("policy_id", value)}
        />
      </div>
      <div className="message-filter-status">
        <Field label="消息状态">
          <Select
            value={search.get("status") ?? ""}
            onChange={(event) => setFilter("status", event.target.value)}
          >
            <option value="">全部状态</option>
            {Object.entries(MessagePresentation.statuses).map(
              ([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ),
            )}
          </Select>
        </Field>
      </div>
      <div className="message-filter-source">
        <Field label="来源编号">
          <Input
            value={source}
            onChange={(event) => setSource(event.target.value)}
          />
        </Field>
      </div>
      <div className="message-filter-topic">
        <Field label="Topic">
          <Input
            value={topic}
            maxLength={kafkaTriggerConstraints.topicMaxLength}
            onChange={(event) => setTopic(event.target.value)}
          />
        </Field>
      </div>
      <div className="message-filter-range">
        <Field label="接收时间范围" error={rangeError}>
          <DateTimeRangePicker
            value={{ start: from, end: to }}
            validateRange={(value) =>
              validateMessageTimeRange(value, rangeOrigin)
            }
            onChange={(value) => {
              setFrom(value.start);
              setTo(value.end);
              setRangeError("");
            }}
          />
        </Field>
        <div className="message-filter-actions">
          <Button type="submit">应用范围</Button>
          <Button
            variant="quiet"
            aria-label="重置来源与时间筛选"
            disabled={!applied && !source && !topic && !from && !to}
            onClick={resetRange}
          >
            重置
          </Button>
        </div>
        <Checkbox
          label="仅未归类消息"
          checked={search.get("unclassified") === "true"}
          onChange={(event) =>
            setFilter("unclassified", event.target.checked ? "true" : "")
          }
        />
        <small className="message-filter-timezone">
          时区：{browserTimeZone()}
        </small>
      </div>
    </form>
  );
}
