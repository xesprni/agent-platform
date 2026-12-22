/** 区分确定拒绝与结果未知；调用方据此阻止同次副作用写入重发。 */
import { ApiError, errorMessage } from "../../api/client";

/** 单次写入中已知业务拒绝原样抛出，其余错误标记为结果未知。 */
export class ConnectionWriteUnknownError extends Error {}
export async function confirmConnectionWrite<T>(
  write: () => Promise<T>,
): Promise<T> {
  try {
    return await write();
  } catch (cause) {
    if (cause instanceof ApiError && cause.status < 500) throw cause;
    throw new ConnectionWriteUnknownError(
      `${errorMessage(cause)} 本次写入结果尚未确认；重试前请先核对目录，以免重复创建或提交。`,
    );
  }
}
