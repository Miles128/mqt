import { cancelActiveMiningTask } from "../../researchTask";

/** 运行中的后台研究任务：请求服务端取消（协作式，当前步骤结束后退出）。 */
export function CancelTaskButton({
  visible,
  onError,
}: {
  visible: boolean;
  onError: (msg: string) => void;
}) {
  if (!visible) return null;
  return (
    <button
      className="btn btn-ghost"
      onClick={() =>
        void cancelActiveMiningTask()
          .then((ok) => {
            if (!ok) onError("当前没有可取消的任务");
          })
          .catch((e) => onError((e as Error).message))
      }
    >
      取消任务
    </button>
  );
}
