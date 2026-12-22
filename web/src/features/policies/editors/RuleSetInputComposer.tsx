/** 通过既有输入绑定把多个上游输出字段合成为当前节点的输入对象。 */
import { useState } from "react";
import { type PolicyBundle, type PolicyNode } from "../../../api/contracts";
import { Button, CodeBlock, Disclosure } from "../../../components/ui";
import { inputSources, nextInputName } from "./inputSources";
import { NodeInputFields } from "./NodeInputFields";
import { MappingEditor } from "./MappingEditor";

export function RuleSetInputComposer({
  node,
  bundle,
  disabled,
  onChange,
}: {
  node: PolicyNode;
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (bindings: PolicyNode["bindings"]) => void;
}) {
  const sources = inputSources(bundle, node);
  const legacyId = node.config.inherit_input_from;
  const legacy = Boolean(legacyId);
  // 手动输入 nodes.xxx 时会出现隐式依赖，继续使用同一编辑器以保留焦点。
  const [startedWithoutSources] = useState(!sources.length);
  const manual =
    !legacy &&
    (!sources.length ||
      (startedWithoutSources &&
        !bundle.graph.edges.some((edge) => edge.target === node.id)));
  const selected = new Set(Object.values(node.bindings));
  const suggestions = sources.flatMap((source) => [
    ...(source.wholeOutput ? [source.root] : []),
    ...source.fields.map((field) => `${source.root}.${field}`),
  ]);
  const mapping = legacy
    ? `完整继承 ${sources.find((source) => source.id === legacyId)?.name ?? legacyId} 的输出对象`
    : JSON.stringify(node.bindings, null, 2);

  function pick(source: (typeof sources)[number], field?: string) {
    const path = field ? `${source.root}.${field}` : source.root;
    if (disabled || legacy || selected.has(path)) return;
    const key = nextInputName(node.bindings, source.id, field);
    onChange({ ...node.bindings, [key]: path });
  }

  return (
    <div className="ruleset-input-composer">
      <section aria-label="上游输出">
        <h4>{manual ? "选择来源" : "上游输出 JSON"}</h4>
        {manual && (
          <>
            <p className="muted">选择已有字段，或填写请求中的字段名。</p>
            <NodeInputFields
              node={node}
              bundle={bundle}
              disabled={disabled}
              onChange={onChange}
            />
          </>
        )}
        {!manual &&
          sources.map((source) => (
            <div className="ruleset-input-source" key={source.id}>
              <strong>{source.name}</strong>
              {source.name !== source.id && (
                <small className="muted"> · {source.id}</small>
              )}
              {Object.keys(source.schema).length > 0 ? (
                <Disclosure
                  title={`查看 ${source.name} 的输出格式`}
                  keepMounted={false}
                >
                  <CodeBlock
                    language="json"
                    text={JSON.stringify(source.schema, null, 2)}
                  />
                </Disclosure>
              ) : (
                <p className="muted">该节点未声明输出格式。</p>
              )}
              {!legacy && (
                <div className="ruleset-input-fields">
                  {source.wholeOutput && (
                    <Button
                      disabled={disabled || selected.has(source.root)}
                      aria-label={`添加 ${source.name} 的完整输出`}
                      onClick={() => pick(source)}
                    >
                      {selected.has(source.root)
                        ? "已选完整输出"
                        : "添加完整输出"}
                    </Button>
                  )}
                  {source.fields.map((field) => {
                    const added = selected.has(`${source.root}.${field}`);
                    return (
                      <Button
                        key={field}
                        disabled={disabled || added}
                        aria-label={`添加 ${source.name} 的 ${field}`}
                        onClick={() => pick(source, field)}
                      >
                        {added ? `${field} · 已选` : `+ ${field}`}
                      </Button>
                    );
                  })}
                </div>
              )}
            </div>
          ))}
      </section>
      <section aria-label="本节点输入">
        <h4>本节点输入</h4>
        {legacy ? (
          <>
            <p className="muted">{mapping}</p>
            <Button disabled={disabled} onClick={() => onChange({})}>
              改为字段合成
            </Button>
          </>
        ) : (
          <>
            <p className="muted">
              运行时按来源路径取值，组装成一个 JSON 对象。
            </p>
            <CodeBlock language="json" text={mapping} />
            {!manual && (
              <Disclosure title="调整字段名与来源">
                <MappingEditor
                  label="输入绑定"
                  value={node.bindings}
                  valueLabel="来源路径"
                  placeholder="request.amount 或 nodes.source.score"
                  suggestions={suggestions}
                  renameFields
                  disabled={disabled}
                  onChange={onChange}
                />
              </Disclosure>
            )}
          </>
        )}
      </section>
    </div>
  );
}
