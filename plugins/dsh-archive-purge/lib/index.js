// DeepSeek Harness 插件 (宿主端): dsh-archive-purge
// 在 WebUI 设置页里提供「清理归档会话」入口的后端处理。
// 只注册本地 HTTP 路由, 不修改任何官方文件/包。
//
// 提供的接口 (路由 /__dsh/archive-purge, 均要求自定义头 X-DSH-Plugin-Purge: 1):
//   GET  -> 列出全部已归档会话 (id / 标题 / 所属工作区 / 是否运行中), 供前端勾选。
//   POST -> 永久删除会话。请求体可为 JSON {"ids": ["会话A", "会话B"]} 仅删除所选;
//          省略 ids (或空数组) 时删除全部已归档会话。
//
// 删除行为 (与 GUI 启动器的 purge_session / purge_archived_sessions 语义一致):
//   1) 跳过仍在运行的会话;
//   2) 删除会话日志目录 (DSH_HOME/sessions/<工作区>/<会话ID>/);
//   3) 从所在工作区的 sessionIds 中摘除 (workspace.detachSession)。
// 投影缓存 (session_projcache.json) 里的旧行仅为缓存, 无害, 留待 dsh 自行覆盖。
// 说明: dsh 官方没有"取消归档/删除归档"接口, 摘除后 archivedSessionIds 中
// 会残留一个不再指向任何会话的 id, 纯属隐藏标记, 不影响任何功能。

import { readdir, readFile, stat, rm } from "node:fs/promises";
import { join } from "node:path";
import { homedir } from "node:os";

const name = "dsh-archive-purge";
const inject = ["webServer", "workspaceRegistry", "sessions"];

const ROUTE_PATH = "/__dsh/archive-purge";
// 自定义头: 跨域请求无法携带该头 (会触发 CORS 预检且本服务不返回 CORS 头),
// 防止外部网页对本地端口发起删除请求。
const GUARD_HEADER = "x-dsh-plugin-purge";

function dshHome() {
	return process.env.DSH_HOME || join(homedir(), ".dsh");
}

/**
 * 取一个工作区的主目录 (兼容 dsh 0.3.x 与 0.4.x):
 *   - dsh 0.4.x 工作区环境模型移除了 Workspace.path, 主目录改由
 *     defaultEnvironmentId + workspaceRegistry.environments.mainDirectory(id) 获取;
 *   - 旧版 dsh 直接使用工作区实体的 path 字段。
 * @param {object} ctx - cordis 宿主上下文。
 * @param {object} workspace - 工作区实体。
 * @returns {string} 工作区主目录绝对路径, 取不到时返回空串。
 */
function workspaceMainDirectoryOf(ctx, workspace) {
	if (!workspace || typeof workspace !== "object") return "";
	// 1) dsh 0.4.x+: 工作区环境模型, 主目录由默认环境提供 (mainDirectory 为同步方法)。
	try {
		const registry = ctx && typeof ctx.get === "function" ? ctx.get("workspaceRegistry") : undefined;
		const environments = registry && registry.environments;
		if (environments && typeof environments.mainDirectory === "function"
			&& typeof workspace.defaultEnvironmentId === "string" && workspace.defaultEnvironmentId !== "") {
			const directory = environments.mainDirectory(workspace.defaultEnvironmentId);
			if (typeof directory === "string" && directory !== "") return directory;
		}
	} catch { /* 新 API 不可用则回退旧字段 */ }
	// 2) 旧版 dsh: 工作区实体自带 path 字段。
	return typeof workspace.path === "string" ? workspace.path : "";
}

function sendJson(res, status, payload) {
	const body = JSON.stringify(payload);
	res.writeHead(status, { "content-type": "application/json; charset=utf-8" });
	res.end(body);
}

/** 读取并解析请求体 JSON, 空请求体或解析失败均返回空对象。 */
function readJsonBody(req) {
	return new Promise((resolve, reject) => {
		let raw = "";
		req.on("data", (chunk) => {
			raw += chunk;
			if (raw.length > 1024 * 1024) {
				reject(new Error("请求体过大"));
				req.destroy();
			}
		});
		req.on("end", () => {
			if (!raw) return resolve({});
			try {
				resolve(JSON.parse(raw));
			} catch {
				resolve({});
			}
		});
		req.on("error", reject);
	});
}

/**
 * 读取运行中会话的实时标题 (dsh 0.4.x+)。
 * 旧实现调用的 ctx.sessions.list.getSnapshot() 已不存在, 改为
 * sessions.get(sessionId) + sessionProjections.getProjections(session, ["title"])。
 */
function liveSessionTitleOf(ctx, sessionId) {
	try {
		const sessionsService = ctx && (ctx.sessions || (typeof ctx.get === "function" ? ctx.get("sessions") : undefined));
		const session = sessionsService && typeof sessionsService.get === "function" ? sessionsService.get(sessionId) : undefined;
		if (session === undefined || session === null) return "";
		const projections = ctx.sessionProjections || (typeof ctx.get === "function" ? ctx.get("sessionProjections") : undefined);
		if (projections !== undefined && projections !== null) {
			const readProjections = typeof projections.getProjections === "function" ? projections.getProjections
				: (typeof projections.snapshot === "function" ? projections.snapshot : undefined);
			if (readProjections !== undefined) {
				const snapshot = readProjections.call(projections, session, ["title"]);
				const title = snapshot && snapshot.values ? snapshot.values.title : undefined;
				if (typeof title === "string" && title.trim() !== "") return title.trim();
			}
		}
		if (typeof session.displayTitle === "string" && session.displayTitle.trim() !== "") return session.displayTitle.trim();
		if (typeof session.title === "string" && session.title.trim() !== "") return session.title.trim();
	} catch { /* 读取失败按无实时标题处理 */ }
	return "";
}

/** 尽力读取会话标题 (来自投影缓存 session_projcache.json), 读不到返回 null。 */
/** 如果 sessionId 带 "session-" 前缀则去掉, 确保拿到纯 UUID */
function normalizeSessionId(sessionId) {
    return sessionId && sessionId.startsWith("session-") ? sessionId.slice("session-".length) : sessionId;
}

async function readSessionTitle(sessionId) {
  const id = normalizeSessionId(sessionId);
  try {
          // DSH 0.1.2-rc.1: projcache 改成按 session 分文件存储
          // 路径: storages/session_projcache/sessions/session-{sessionId}.json
          // ⚠️ 注意文件名前缀是 "session-" + uuid, 不是纯 uuid!
          const projPath = join(dshHome(), "storages", "session_projcache", "sessions", "session-" + id + ".json");
          let raw;
          try {
                  raw = await readFile(projPath, "utf8");
          } catch (e) {
                  // fallback: 旧版单文件
                  try { raw = await readFile(join(dshHome(), "storages", "session_projcache.json"), "utf8"); } catch { raw = null; }
          }
          if (raw) {
                  const text = raw.charCodeAt(0) === 0xfeff ? raw.slice(1) : raw;
                  const data = JSON.parse(text);
                  // 新版格式: { version: 5, record: { rows: { title: { val: "..." } } } }
                  if (data && data.record && data.record.rows && data.record.rows.title && typeof data.record.rows.title.val === "string") {
                          const t = data.record.rows.title.val.trim();
                          if (t.length > 0) return t;
                  }
                  // 旧版格式 fallback
                  const rows = data && data.tables && data.tables.sessions;
                  if (rows && typeof rows === "object") {
                          const row = rows[sessionId];
                          const title = row && row.rows && row.rows.title && row.rows.title.val;
                          if (typeof title === "string" && title.trim().length > 0) return title.trim();
                  }
          }
          // 终极 fallback: 从 session.jsonl.zstd 里的 session/title 事件提取
          try {
                  const home = dshHome();
                  const sessionsRoot = join(home, "sessions");
                  // 遍历 sessionsRoot 下的所有 workspace 目录, 找 session-{uuid}/session.jsonl.zstd
                  const workspaces = await readdir(sessionsRoot);
                  for (const ws of workspaces) {
                          const dirPath = join(sessionsRoot, ws, "session-" + sessionId);
                          const zstdPath = join(dirPath, "session.jsonl.zstd");
                          let buf;
                          try { buf = await readFile(zstdPath); } catch { continue; }
                          // 用 Node 内置 zlib 解压
                          const frames = []; let i = 0;
                          const MAGIC = Buffer.from([0x28, 0xb5, 0x2f, 0xfd]);
                          while (i < buf.length) {
                                  let j = buf.indexOf(MAGIC, i + 4);
                                  if (j < 0) j = buf.length;
                                  frames.push(buf.subarray(i, j));
                                  i = j;
                          }
                          const text = Buffer.concat(frames.map(fr => zlib.zstdDecompressSync(fr))).toString("utf8");
                          const lines = text.split("\n").filter(l => l.trim());
                          for (let k = lines.length - 1; k >= 0; k--) {
                                  try {
                                          const obj = JSON.parse(lines[k]);
                                          if (obj.type === "session/title" && obj.data && typeof obj.data.title === "string") {
                                                  const t = obj.data.title.trim();
                                                  if (t.length > 0) return t;
                                          }
                                  } catch { /* skip bad line */ }
                          }
                  }
          } catch { /* ignore fallback errors */ }
          return null;
  } catch {
          return null;
  }
}

/** 列出全部已归档会话, 附带展示所需元数据。 */
async function listArchived(ctx) {
	const registry = ctx.workspaceRegistry;
	const sessionsService = ctx.sessions;
	const sessions = [];
	for (const id of registry.archivedSessionIds) {
		let workspaceTitle = null;
		let workspacePath = null;
		for (const entity of registry.list()) {
			if (entity.sessionIds.includes(id)) {
				workspaceTitle = entity.title;
				workspacePath = workspaceMainDirectoryOf(ctx, entity);
				break;
			}
		}
		let liveDisplayTitle = null;
		try {
		    liveDisplayTitle = liveSessionTitleOf(ctx, id) || null;
		} catch {}
		sessions.push({
			id,
			title: liveDisplayTitle || await readSessionTitle(id), displayTitle: liveDisplayTitle || await readSessionTitle(id) || id,
			workspaceTitle,
			workspacePath,
			running: sessionsService !== void 0 && sessionsService.get(id) !== void 0
		});
	}
	return { ok: true, total: sessions.length, sessions };
}

/** 在 sessions 根目录下按会话 id 查找并删除其日志目录, 找到并删除返回 true。 */
async function removeSessionDir(sessionsRoot, sessionId) {
	let entries;
	try {
		entries = await readdir(sessionsRoot, { withFileTypes: true });
	} catch {
		return false;
	}
	for (const entry of entries) {
		if (!entry.isDirectory()) continue;
		const candidate = join(sessionsRoot, entry.name, sessionId);
		let st;
		try {
			st = await stat(candidate);
		} catch {
			continue;
		}
		if (st.isDirectory()) {
			await rm(candidate, { recursive: true, force: true });
			return true;
		}
	}
	return false;
}

/** 永久删除指定会话 (selectedIds 为空时删除全部已归档会话), 返回汇总结果。 */
async function purgeSessions(ctx, selectedIds) {
	const registry = ctx.workspaceRegistry;
	const sessionsRoot = join(dshHome(), "sessions");
	const archived = [...registry.archivedSessionIds];
	// 指定了 ids 时只处理所选; 未指定时处理全部归档会话; 结果去重
	const hasSelection = Array.isArray(selectedIds) && selectedIds.length > 0;
	const targets = hasSelection
		? [...new Set(selectedIds.filter((id) => typeof id === "string" && id))]
		: archived;
	const results = [];
	let deleted = 0;
	let detachedOnly = 0;
	let skippedLive = 0;
	let errors = 0;
	const sessionsService = ctx.sessions;

	for (const id of targets) {
		// 跳过仍在运行的会话
		if (sessionsService !== void 0 && sessionsService.get(id) !== void 0) {
			skippedLive++;
			results.push({ id, status: "skipped-live" });
			continue;
		}
		// 1) 删除日志文件
		let fileDeleted = false;
		try {
			fileDeleted = await removeSessionDir(sessionsRoot, id);
		} catch (error) {
			errors++;
			results.push({
				id,
				status: "file-error",
				error: String((error && error.message) || error)
			});
			continue;
		}
		// 2) 从所有工作区记录中摘除 (detachSession 对未挂载的 id 是幂等空操作)
		for (const entity of registry.list()) {
			await entity.detachSession(id);
		}
		if (fileDeleted) {
			deleted++;
			results.push({ id, status: "deleted" });
		} else {
			detachedOnly++;
			results.push({ id, status: "detached-only", note: "未找到日志目录(可能已删过)" });
		}
	}

	return {
		ok: true,
		total: targets.length,
		deleted,
		detachedOnly,
		skippedLive,
		errors,
		results
	};
}

function apply(ctx) {
	// 注意: ctx.effect 会把传入回调的返回值当作清理函数, 因此必须把
	// webServer.register(...) 包进回调里 (返回值即注销函数), 不能先注册再把
	// 注销函数直接传给 effect, 否则路由注册后会被立即注销 (HTTP 405)。
	ctx.effect(() => ctx.webServer.register({
		kind: "exact",
		path: ROUTE_PATH,
		handler: async (req, res) => {
			// GET: 列出已归档会话
			if (req.method === "GET") {
				if (req.headers[GUARD_HEADER] !== "1") {
					res.writeHead(403);
					res.end();
					return;
				}
				try {
					sendJson(res, 200, await listArchived(ctx));
				} catch (error) {
					sendJson(res, 500, {
						ok: false,
						error: String((error && error.message) || error)
					});
				}
				return;
			}
			// 仅允许 POST 执行删除
			if (req.method !== "POST") {
				sendJson(res, 405, { ok: false, error: "Method Not Allowed (use GET or POST)" });
				return;
			}
			if (req.headers[GUARD_HEADER] !== "1") {
				res.writeHead(403);
				res.end();
				return;
			}
			try {
				const body = await readJsonBody(req);
				const ids = Array.isArray(body.ids) ? body.ids : undefined;
				sendJson(res, 200, await purgeSessions(ctx, ids));
			} catch (error) {
				sendJson(res, 500, {
					ok: false,
					error: String((error && error.message) || error)
				});
			}
		}
	}), "dsh-archive-purge: route");
}

export { apply, inject, name };


