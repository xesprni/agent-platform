# 资源目录短操作

`ResourceDeleteAction`封装确认和请求阶段，不知道具体业务API。调用方提供公开目标、CAS版本说明及remove/read/reload，模块继续拥有权限、传输类型和资源路径。软删成功回执必须匹配id并有deleted_at；未知结果跨关闭重开保留，只允许GET核验，不凭目录消失推断成功，不自动重发DELETE。

内存待核验表按可信身份、类型、对象隔离，最多128项；仅保留阶段，不保存凭据和业务正文。确定的4xx拒绝允许修正后重新确认；网络、5xx、响应契约错误均标记未知。写成功后列表重读失败保留submitted，再确认只重读。历史保留和真实删除约束仍由后端服务保证。

`useDirectoryPageBounds`只根据完成且成功的权威total收缩无效末页，避免删除末条后空页；分页容量与URL由共享useListPagination拥有。

模块测试覆盖取消零写入、单次发送、未知重开核验、身份失效与末页边界；真实资源删除不用用户目录作为验收数据。

`useActionQueryFeedback`按查询回调身份归属动作刷新失败，仅由确认会话显示对应错误，新的分页/筛选请求照常反馈；普通刷新清除该归属。`DirectoryPageQuery`使API和选择器都明确传递page/pageSize。
