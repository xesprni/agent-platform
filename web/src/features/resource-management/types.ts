/** 主目录和资源选择器显式传递分页容量，禁止只改变控件而沿用固定limit。 */
export interface DirectoryPageQuery {
  page: number;
  pageSize: number;
}
