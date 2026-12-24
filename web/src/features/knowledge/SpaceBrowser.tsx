/** 空间内的目录、检索及预览协调。进入目录时只读取该层子项，树视图按页取子树。 */
import { useCallback, useState } from "react";
import {
  ArrowUp,
  ChevronRight,
  FileText,
  Folder,
  FolderTree,
  Plus,
  RefreshCw,
  Upload,
} from "lucide-react";
import { Button, IconButton, Loading } from "../../components/ui";
import { DiagnosticText } from "../../components/DebugMode";
import { useRequest } from "../../hooks/useRequest";
import { spaceApi, SpaceLimits, labelOf, type Space } from "./spaceApi";
import { ResourcePreview } from "./ResourcePreview";
import { ResourceSearch } from "./ResourceSearch";
import { SpaceEditor } from "./SpaceEditor";

interface Props {
  space: Space;
  writable: boolean;
}
export function SpaceBrowser({ space, writable }: Props) {
  const [folder, setFolder] = useState(space.root);
  const [selected, setSelected] = useState(space.root);
  const [tree, setTree] = useState(true);
  const [page, setPage] = useState(0);
  const [version, setVersion] = useState(0);
  const [message, setMessage] = useState("");
  const [editor, setEditor] = useState<"write" | "upload">();
  const directory = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        spaceApi.browse(
          space.id,
          {
            path: folder,
            tree,
            offset: page * SpaceLimits.page,
            limit: SpaceLimits.page,
          },
          signal,
        ),
      [space.id, folder, tree, page],
    ),
  );
  function enter(uri: string) {
    setFolder(uri);
    setSelected(uri);
    setPage(0);
  }
  function refresh() {
    directory.reload();
    setVersion((value) => value + 1);
  }
  function imported(notice: string) {
    setEditor(undefined);
    setMessage(notice);
    enter(folder);
    if (page === 0) directory.reload();
    setVersion((value) => value + 1);
  }
  function removed() {
    setMessage("资源已删除，索引可能仍在更新。");
    enter(space.root);
    if (folder === space.root && page === 0) directory.reload();
    setVersion((value) => value + 1);
  }
  return (
    <>
      <section className="ov-directory" aria-label="目录与文档">
        <header className="ov-toolbar">
          <h2>目录与文档</h2>
          <IconButton label="刷新目录" variant="quiet" onClick={refresh}>
            <RefreshCw size={15} aria-hidden="true" />
          </IconButton>
          {writable && (
            <>
              <Button
                icon={<Upload size={15} aria-hidden="true" />}
                onClick={() => setEditor("upload")}
              >
                上传
              </Button>
              <Button
                icon={<Plus size={15} aria-hidden="true" />}
                onClick={() => setEditor("write")}
              >
                新建文档
              </Button>
            </>
          )}
        </header>
        <ResourceSearch key={version} space={space} choose={setSelected} />
        {message && (
          <p role="status" className="ov-hint">
            {message}
          </p>
        )}
        <nav className="ov-toolbar" aria-label="目录位置">
          {folder !== space.root && (
            <IconButton
              label="上一级"
              variant="quiet"
              onClick={() => enter(folder.slice(0, folder.lastIndexOf("/")))}
            >
              <ArrowUp size={15} aria-hidden="true" />
            </IconButton>
          )}
          <Button
            variant="quiet"
            onClick={() => setSelected(folder)}
            className="ov-folder"
          >
            {labelOf(space, folder)}
          </Button>
          <Button
            variant="quiet"
            aria-pressed={tree}
            onClick={() => {
              setTree(!tree);
              setPage(0);
            }}
            icon={<FolderTree size={15} aria-hidden="true" />}
          >
            目录树
          </Button>
        </nav>
        {directory.loading && <Loading loading />}
        {directory.error && (
          <p role="alert">
            <DiagnosticText value={directory.error} />
          </p>
        )}
        {directory.data?.items.length === 0 && (
          <p className="ov-hint">
            当前目录为空。新建或上传文档后，可在此查看索引内容。
          </p>
        )}
        <ul className="ov-list">
          {directory.data?.items.map((item) => {
            const depth =
              item.uri.slice(folder.length + 1).split("/").length - 1;
            const name = labelOf(space, item.uri);
            return (
              <li
                key={item.uri}
                style={{ paddingInlineStart: `${Math.min(4, depth)}em` }}
              >
                <Button
                  variant="quiet"
                  className="ov-node"
                  aria-pressed={selected === item.uri}
                  onClick={() => setSelected(item.uri)}
                  icon={
                    item.directory ? (
                      <Folder size={16} aria-hidden="true" />
                    ) : (
                      <FileText size={16} aria-hidden="true" />
                    )
                  }
                >
                  <span>{name}</span>
                  {!item.abstract && <small>暂无摘要</small>}
                </Button>
                {item.directory && (
                  <IconButton
                    label={`进入目录 ${name}`}
                    variant="quiet"
                    onClick={() => enter(item.uri)}
                  >
                    <ChevronRight size={16} aria-hidden="true" />
                  </IconButton>
                )}
              </li>
            );
          })}
        </ul>
        {(page > 0 || directory.data?.has_more) && (
          <div className="ov-toolbar">
            <Button disabled={!page} onClick={() => setPage(page - 1)}>
              上一页
            </Button>
            <Button
              disabled={!directory.data?.has_more}
              onClick={() => setPage(page + 1)}
            >
              下一页
            </Button>
          </div>
        )}
      </section>
      <ResourcePreview
        key={selected + version}
        space={space}
        uri={selected}
        writable={writable}
        onDelete={removed}
      />
      {editor && (
        <SpaceEditor
          target={{ kind: editor, space, path: folder, imported }}
          close={() => setEditor(undefined)}
        />
      )}
    </>
  );
}
