/** 按问题测试语义检索，或以文件名定位授权资源。结果只引用当前空间。 */
import { useCallback, useState } from "react";
import { Search } from "lucide-react";
import { Button, Input, Loading, Select } from "../../components/ui";
import { DiagnosticText } from "../../components/DebugMode";
import { useRequest } from "../../hooks/useRequest";
import { spaceApi, type Space, type SearchMode } from "./spaceApi";

interface Props {
  space: Space;
  choose: (uri: string) => void;
}
interface Question {
  mode: SearchMode;
  query: string;
}
export function ResourceSearch({ space, choose }: Props) {
  const [input, setInput] = useState("");
  const [mode, setMode] = useState<SearchMode>("semantic");
  const [question, setQuestion] = useState<Question>();
  const results = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        question
          ? spaceApi.search(space.id, question, signal)
          : Promise.resolve([]),
      [question, space.id],
    ),
  );
  return (
    <>
      <form
        className="ov-search"
        aria-label="测试检索"
        onSubmit={(event) => {
          event.preventDefault();
          if (input.trim()) setQuestion({ query: input.trim(), mode });
        }}
      >
        <Select
          aria-label="检索方式"
          value={mode}
          onChange={(event) => {
            setMode(event.target.value === "path" ? "path" : "semantic");
            setQuestion(undefined);
          }}
        >
          <option value="semantic">语义检索</option>
          <option value="path">路径查找</option>
        </Select>
        <Input
          aria-label={mode === "semantic" ? "测试问题" : "文件名关键词"}
          value={input}
          onChange={(event) => setInput(event.target.value)}
          placeholder={
            mode === "semantic" ? "输入问题，测试库内检索" : "输入文件名关键词"
          }
          maxLength={1000}
        />
        <Button
          type="submit"
          disabled={!input.trim()}
          loading={Boolean(question) && results.loading}
          icon={<Search size={14} aria-hidden="true" />}
        >
          检索
        </Button>
      </form>
      <span className="sr-only" aria-live="polite" aria-atomic="true">
        {question &&
          (results.loading
            ? "正在检索"
            : !results.error &&
              "检索完成，共 " + (results.data?.length ?? 0) + " 条结果")}
      </span>
      {question && (
        <section aria-label="命中结果" className="ov-results">
          <header className="ov-toolbar">
            <strong>“{question.query}” 的结果</strong>
            <Button variant="quiet" onClick={() => setQuestion(undefined)}>
              收起结果
            </Button>
          </header>
          {results.error && (
            <p role="alert">
              <DiagnosticText value={results.error} />
            </p>
          )}
          {results.loading && <Loading loading />}
          {!results.loading && results.data?.length === 0 && (
            <p className="ov-hint">未找到匹配内容。新文档可能仍在索引中。</p>
          )}
          {results.data?.map((hit, index) => (
            <Button
              key={index}
              className="ov-hit"
              variant="quiet"
              onClick={() => choose(hit.uri)}
            >
              <strong>
                {hit.uri === space.root
                  ? space.name
                  : hit.uri.slice(space.root.length + 1)}{" "}
                {hit.layer}
              </strong>
              {hit.score !== null && (
                <span>匹配度 {(hit.score * 100).toFixed(1)}%</span>
              )}
              <span>{hit.snippet || hit.abstract || hit.overview}</span>
            </Button>
          ))}
        </section>
      )}
    </>
  );
}
