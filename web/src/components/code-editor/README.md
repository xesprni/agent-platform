# 共享代码编辑器

`CodeEditor`按需加载CodeMirror6，不持有业务API、权限推断或保存事务。上层传入稳定的`documentId`、完整`value`、有限`language`、`readOnly`和回调；`onChange(value, documentId)`将内容交回唯一业务草稿，`onSaveRequest`响应Ctrl/Cmd+S。

每个挂载工作区只有一个EditorView，文件EditorState按身份缓存，切换保留撤销/选择/滚动。传入`documentIds`用于移除已删除文件的状态，缓存最多64份；跨资产或修订须更换命名空间，路由离开销毁View/监听与缓存。外部值真正变化时用不计历史的事务同步，普通受控回写不替换全文，不把输入法组合拆成新状态。

核心与语言依赖均直接精确锁定，语言通过有限动态import表加载；不会执行脚本或连接语言服务器。加载失败保留草稿，提供重试与共享Textarea应急；语法高亮加载失败也不清正文。只读同时设置State.readOnly和View.editable，保存快捷键不触发业务写入。

`CodeEditorSurface.test.tsx`直接挂载真实CodeMirror，验证切文件/撤销/单View销毁及只读保存门禁。文件包业务交互另有独立测试；实际浏览器负责语法、尺寸、触控/中文IME和隐藏切换测量，jsdom不代表像素或真机证据。
