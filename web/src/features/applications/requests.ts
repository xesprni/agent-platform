/** 应用写DTO从实际端点派生；仅传应用资料及凭据名称，不接受期限或资源授权配置。 */
import type { RequestBody } from "../../api/requests";
export type CreateApplicationRequest = RequestBody<"/admin/riskcenter/applications", "post">;
export type UpdateApplicationRequest = RequestBody<
  "/admin/riskcenter/applications/{application_id}",
  "patch"
>;
export type IssueCredentialRequest = RequestBody<
  "/admin/riskcenter/applications/{application_id}/credentials",
  "post"
>;
