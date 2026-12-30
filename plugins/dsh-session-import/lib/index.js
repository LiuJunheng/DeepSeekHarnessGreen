// DeepSeek Harness 插件 (宿主端): dsh-session-transfer
// 会话导入插件 = 导入 + (hook 官方导出按钮做另存为)。
//
// 导入 (后端):
//   POST /__dsh/session-transfer/upload  -> 接收 WebUI 上传的会话 ZIP / .jsonl,
//         校验格式后写回 DSH 持久化目录 (DSH_HOME/sessions/<项目>/<会话ID>/),
//         并把会话挂到 cwd 对应的工作区。与官方导出互逆。
//
// 导出 (前端直调官方):
//   客户端 Tab 直接 fetch('/api/session.export?sessionId=xxx&includeDescendants=true')
//   拿到 blob → showSaveFilePicker() 弹系统「另存为」对话框。
//   因为同域 (DSH WebUI 自己跑的 localhost), fetch 自动带 Cookie 鉴权,
//   不需要后端代理路由。这样就修复了官方按钮静默下载到默认目录、
//   在桌面壳 WebView2 下用户找不到文件的问题。
//
// 两个路由都要求自定义头 X-DSH-Session-Transfer: 1, 避免被误调。
//
// 写盘格式与官方持久化后端一致:
//   - 目录: sessions/<projectKey>/<encodeSegment(id)>/session.jsonl(.zstd)
//   - zstd: 校验和帧 (header + 事件)
//   - 附件: attachments/v1/objects/<sha256 前两位>/<sha256> (内容寻址)

import { readdir, writeFile, rename, mkdir, rm, realpath, stat } from "node:fs/promises";
import { join, dirname } from "node:path";
import { homedir } from "node:os";
import zlib from "node:zlib";
import { createHash, randomBytes } from "node:crypto";
import { unzipSync } from "fflate";

const name = "dsh-session-import";
const inject = ["webServer", "workspaceRegistry"];

const ROUTE_HEALTH = "/__dsh/session-transfer/health";
const ROUTE_UPLOAD = "/__dsh/session-transfer/upload";
const GUARD_HEADER = "x-dsh-session-transfer";
const MAX_BODY_BYTES = 512 * 1024 * 1024; // 512MB, 覆盖含大量附件的导出包

// ------ 导入部分: 压缩参数 + 校验工具 ------
const ZSTD_CHECKSUM_PARAMS = { params: { [zlib.constants.ZSTD_c_checksumFlag]: 1 } };

function dshHome() {
	return process.env.DSH_HOME || join(homedir(), ".dsh");
}

function sendJson(res, status, payload) {
	const body = JSON.stringify(payload);
	res.writeHead(status, { "content-type": "application/json; charset=utf-8" });
	res.end(body);
}

function isZipBuffer(buf) {
	if (buf.length < 4) return false;
	return buf[0] === 0x50 && buf[1] === 0x4b &&
		(buf[2] === 0x03 || buf[2] === 0x05 || buf[2] === 0x07);
}

/** 读取请求体到 Buffer, 超限抛 TOO_LARGE。 */
function readBody(req, cap) {
	return new Promise((resolve, reject) => {
		const chunks = [];
		let total = 0;
		req.on("data", (chunk) => {
			total += chunk.length;
			if (total > cap) {
				reject(Object.assign(new Error("请求体过大 (超过 512MB)"), { code: "TOO_LARGE" }));
				req.destroy();
				return;
			}
			chunks.push(chunk);
		});
		req.on("end", () => resolve(Buffer.concat(chunks)));
		req.on("error", reject);
	});
}

function encodeSegment(raw) {
	if (raw.length === 0) throw new Error("cannot encode an empty path segment");
	if (raw === ".") return "~002E";
	if (raw === "..") return "~002E~002E";
	let out = "";
	for (let i = 0; i < raw.length; i++) {
		const code = raw.charCodeAt(i);
		const ch = String.fromCharCode(code);
		if (ch !== "~" && /^[A-Za-z0-9._-]$/.test(ch)) out += ch;
		else out += "~" + code.toString(16).toUpperCase().padStart(4, "0");
	}
	return out;
}

function projectKey(cwd) {
	if (cwd.length === 0) throw new Error("cannot encode an empty project path");
	let readable = "";
	let separatorRun = false;
	for (let i = 0; i < cwd.length; i++) {
		const code = cwd.charCodeAt(i);
		const ch = String.fromCharCode(code);
		if (ch === "/" || ch === "\\" || ch === ":") {
			if (!separatorRun) readable += "-";
			separatorRun = true;
		} else if (ch !== "~" && /^[A-Za-z0-9._-]$/.test(ch)) {
			readable += ch;
			separatorRun = false;
		} else {
			readable += "~" + code.toString(16).toUpperCase().padStart(4, "0");
			separatorRun = false;
		}
	}
	return `--${(readable.replace(/^-+/, "") || "root").slice(0, 251)}--`;
}

function parseLogText(text, label) {
	const trimmed = text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
	const lines = trimmed.split("\n");
	const first = lines.findIndex((l) => l.trim().length > 0);
	if (first === -1) throw new Error(`${label}: 文件为空`);
	const headerLine = lines[first].trim();
	let header;
	try { header = JSON.parse(headerLine); } catch { throw new Error(`${label}: 首行不是合法 JSON`); }
	if (header === null || typeof header !== "object" || header.type !== "session") throw new Error(`${label}: 首行不是会话 header (缺 type: "session")`);
	// 跨版本容错: 不校验 header.version。稳定版(v2)与 0.1.5-alpha(v3) 物理行结构兼容,
	// v3 会话 header 的 version 字段实测为 0, 强制校验会导致合法日志被拒。
	if (typeof header.id !== "string" || header.id.length === 0) throw new Error(`${label}: header 缺少非空 id`);
	if (typeof header.createdAt !== "number" || !Number.isSafeInteger(header.createdAt) || header.createdAt < 0) throw new Error(`${label}: header.createdAt 非法`);
	if (typeof header.delegationDepth !== "number" || !Number.isSafeInteger(header.delegationDepth) || header.delegationDepth < 0) throw new Error(`${label}: header.delegationDepth 非法`);
	if (Object.hasOwn(header, "sandboxMode") || Object.hasOwn(header, "approvalPolicy")) throw new Error(`${label}: header 使用了已退役的 policy 字段 (sandboxMode/approvalPolicy), 拒绝导入`);
	if (header.cwd !== void 0 && typeof header.cwd !== "string") throw new Error(`${label}: header.cwd 非法`);
	const body = [];
	for (let i = first + 1; i < lines.length; i++) {
		const line = lines[i];
		if (line.trim().length === 0) continue;
		try { JSON.parse(line); } catch { throw new Error(`${label}: 第 ${i + 1} 行不是合法 JSON 行`); }
		body.push(line);
	}
	return { header, body };
}

function compressFrame(text) { return zlib.zstdCompressSync(Buffer.from(text, "utf8"), ZSTD_CHECKSUM_PARAMS); }

/**
 * 探测现有会话持久化布局 (兼容不同 dsh 版本):
 *   - 文件名: v0 用 session.jsonl(.zstd), v1+ 用 session.vN.jsonl(.zstd) (当前 dsh 0.3/0.4 为 v4);
 *   - 压缩: 已有 .zstd 文件则用 zstd, 仅明文则用 none。
 * @param {string} sessionsRoot - DSH_HOME/sessions 目录。
 * @returns {{compression: string, suffix: (string|null), foundExisting: boolean}}
 *   suffix 为 ".v4" 这样的版本后缀; 未发现任何历史会话时为 null, 由导入 header.version 决定。
 */
async function detectSessionStorageLayout(sessionsRoot) {
	let sawZstd = false, sawPlain = false;
	let maxVersion = null;
	let projects;
	try { projects = await readdir(sessionsRoot, { withFileTypes: true }); } catch { return { compression: "zstd", suffix: null, foundExisting: false }; }
	for (const project of projects) {
		if (!project.isDirectory()) continue;
		let dirs;
		try { dirs = await readdir(join(sessionsRoot, project.name), { withFileTypes: true }); } catch { continue; }
		for (const d of dirs) {
			if (!d.isDirectory()) continue;
			const dir = join(sessionsRoot, project.name, d.name);
			let files;
			try { files = await readdir(dir, { withFileTypes: true }); } catch { continue; }
			for (const file of files) {
				if (!file.isFile()) continue;
				const match = /^session(?:\.v(\d+))?\.jsonl(\.zstd)?$/.exec(file.name);
				if (match === null) continue;
				if (match[2] !== undefined) sawZstd = true;
				else sawPlain = true;
				if (match[1] !== undefined) {
					const version = Number(match[1]);
					if (Number.isInteger(version) && (maxVersion === null || version > maxVersion)) maxVersion = version;
				}
			}
		}
	}
	const foundExisting = sawZstd || sawPlain;
	return {
		compression: sawPlain && !sawZstd ? "none" : "zstd",
		suffix: maxVersion !== null ? ".v" + maxVersion : (foundExisting ? "" : null),
		foundExisting,
	};
}

/** 按探测到的布局/会话 header 版本决定落盘文件名后缀 (v0 无后缀, v1+ 为 .vN)。 */
function storageSuffixFor(layout, header) {
	if (layout.suffix !== null && layout.suffix !== undefined) return layout.suffix;
	const version = header && Number.isInteger(header.version) ? header.version : 4;
	return version > 0 ? ".v" + version : "";
}

async function exists(p) { try { await stat(p); return true; } catch { return false; } }

async function sessionExists(sessionsRoot, id) {
	const encoded = encodeSegment(id);
	let projects;
	try { projects = await readdir(sessionsRoot, { withFileTypes: true }); } catch { return false; }
	for (const project of projects) {
		if (!project.isDirectory()) continue;
		if (await exists(join(sessionsRoot, project.name, encoded))) return true;
	}
	return false;
}

async function atomicWrite(target, data) {
	await mkdir(dirname(target), { recursive: true });
	const tmp = `${target}.${randomBytes(6).toString("hex")}.tmp`;
	await writeFile(tmp, data);
	try { await rename(tmp, target); } catch (error) { await rm(tmp, { force: true }).catch(() => {}); throw error; }
}

async function writeArtifact(sessionsRoot, cwd, id, text, compression, suffix) {
	const dir = join(sessionsRoot, projectKey(cwd), encodeSegment(id));
	const file = join(dir, "session" + (suffix || "") + (compression === "none" ? ".jsonl" : ".jsonl.zstd"));
	if (await exists(file)) return null;
	const lines = text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
	const nl = lines.endsWith("\n") ? "" : "\n";
	const content = compression === "none"
		? Buffer.from(lines + nl, "utf8")
		: Buffer.concat([compressFrame(lines.split("\n", 1)[0] + "\n"), compressFrame(lines.slice(lines.indexOf("\n") + 1) + nl)]);
	await atomicWrite(file, content);
	return file;
}

async function writeAttachment(attachmentsRoot, attachmentId, data) {
	const m = /^sha256:([a-f0-9]{64})$/.exec(String(attachmentId));
	if (m === null) return { status: "skipped", reason: `附件引用不是 sha256 形式: ${attachmentId}` };
	const hex = m[1];
	const digest = createHash("sha256").update(data).digest("hex");
	if (digest !== hex) return { status: "skipped", reason: `附件摘要不匹配 (id=${attachmentId})` };
	const target = join(attachmentsRoot, "objects", hex.slice(0, 2), hex);
	if (await exists(target)) return { status: "exists" };
	try { await atomicWrite(target, data); return { status: "imported" }; }
	catch (error) { return { status: "error", reason: String((error && error.message) || error) }; }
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

async function attachSessionToWorkspace(ctx, sessionId, cwd) {
	const registry = ctx.workspaceRegistry;
	if (registry === void 0) return null;
	let canonical;
	try { canonical = await realpath(cwd); } catch { return null; }
	let workspace = void 0;
	// dsh 0.4.x 提供异步 resolveByPath; 旧版没有该方法则遍历工作区主目录匹配。
	if (typeof registry.resolveByPath === "function") {
		try { workspace = await registry.resolveByPath(canonical); } catch { workspace = void 0; }
	}
	if (workspace === void 0) {
		for (const candidate of registry.list()) {
			try {
				const directory = workspaceMainDirectoryOf(ctx, candidate);
				if (directory !== "" && await realpath(directory) === canonical) { workspace = candidate; break; }
			} catch { /* 忽略单个工作区读取失败 */ }
		}
	}
	if (workspace === void 0) {
		// registry.create() 在 dsh 0.3.x / 0.4.x 均为 async, 必须 await 后才能拿到工作区实体。
		try { workspace = await registry.create(canonical, undefined); } catch { return null; }
	}
	if (workspace === void 0 || workspace === null) return null;
	const workspacePath = workspaceMainDirectoryOf(ctx, workspace) || canonical;
	try { await workspace.attachSession(sessionId); return { id: workspace.id, title: workspace.title, path: workspacePath }; }
	catch (error) { return { id: workspace.id, title: workspace.title, path: workspacePath, attachError: String((error && error.message) || error) }; }
}

/** 导入核心入口 (ZIP 或原始 JSONL → DSH 持久化目录)。 */
async function importPayload(ctx, body, options = {}) {
	const sessionsRoot = join(dshHome(), "sessions");
	const attachmentsRoot = join(dshHome(), "attachments", "v1");
	const layout = options.layout || await detectSessionStorageLayout(sessionsRoot);
	const compression = options.compression || layout.compression;
	let logs = [], media = [];

	if (isZipBuffer(body)) {
		let files;
		try { files = unzipSync(new Uint8Array(body)); } catch (error) { throw new Error("无法解析 ZIP: " + String((error && error.message) || error)); }
		const names = Object.keys(files);
		const rootName = names.find((n) => n === "session.jsonl") ||
			names.find((n) => !n.startsWith("subagents/") && !n.startsWith("media/") && /\.jsonl$/i.test(n));
		if (rootName === void 0) throw new Error("ZIP 里找不到会话日志 (缺少 session.jsonl)");
		logs.push({ text: Buffer.from(files[rootName]).toString("utf8"), label: rootName });
		for (const n of names) { if (n.startsWith("subagents/") && /\.jsonl$/i.test(n)) logs.push({ text: Buffer.from(files[n]).toString("utf8"), label: n }); }
		for (const n of names) { const m = /^media\/(.+)\.(png|jpg|jpeg|webp|gif)$/i.exec(n); if (m !== null) media.push({ id: m[1], data: Buffer.from(files[n]), name: n }); }
	} else { logs.push({ text: body.toString("utf8"), label: "上传的 JSONL" }); }

	if (logs.length === 0) throw new Error("没有可导入的会话日志");
	const parsed = [];
	const seenIds = new Set();
	for (const log of logs) {
		const { header, body: bodyLines } = parseLogText(log.text, log.label);
		if (seenIds.has(header.id)) throw new Error(`${log.label}: 会话 id 重复 (${header.id})`);
		seenIds.add(header.id);
		parsed.push({ header, body: bodyLines, label: log.label });
	}

	const imported = [], skipped = [];
	for (const { header, body: bodyLines, label } of parsed) {
		if (await sessionExists(sessionsRoot, header.id)) { skipped.push({ id: header.id, label, status: "exists", reason: "该会话 id 已存在" }); continue; }
		const text = JSON.stringify(header) + "\n" + bodyLines.join("\n") + "\n";
		const suffix = storageSuffixFor(layout, header);
		const file = await writeArtifact(sessionsRoot, header.cwd ?? "", header.id, text, compression, suffix);
		if (file === null) { skipped.push({ id: header.id, label, status: "exists", reason: "目标文件已存在" }); continue; }
		imported.push({ id: header.id, label, cwd: header.cwd ?? null, events: bodyLines.length, file });
	}

	const mediaResults = { imported: 0, exists: 0, skipped: [] };
	for (const entry of media) {
		const r = await writeAttachment(attachmentsRoot, entry.id, entry.data);
		if (r.status === "imported") mediaResults.imported++;
		else if (r.status === "exists") mediaResults.exists++;
		else mediaResults.skipped.push({ name: entry.name, reason: r.reason });
	}

	const workspaces = [];
	for (const s of imported) { const w = await attachSessionToWorkspace(ctx, s.id, s.cwd); if (w !== null) workspaces.push({ id: s.id, workspace: w }); }
	const root = parsed[0].header;
	return {
		ok: true, compression, suffix: storageSuffixFor(layout, root), sessionId: root.id, cwd: root.cwd ?? null,
		imported: imported.map((s) => ({ id: s.id, label: s.label, events: s.events })),
		skipped, media: { imported: mediaResults.imported, exists: mediaResults.exists, skipped: mediaResults.skipped },
		workspaces, note: "导入完成。请重启 DSH 服务以刷新会话列表（会话列表在启动时从持久化目录加载）。"
	};
}

// ------ apply: 注册两个路由 ------
function apply(ctx) {
	const register = (path, handler, label) => ctx.effect(() => ctx.webServer.register({
		kind: "exact", path, handler
	}), name + ": " + label);

	// Health
	register(ROUTE_HEALTH, async (req, res) => {
		if (req.headers[GUARD_HEADER] !== "1") { res.writeHead(403); res.end(); return; }
		sendJson(res, 200, { ok: true, plugin: name, version: "0.2.0" });
	}, "health");

	// 导入
	register(ROUTE_UPLOAD, async (req, res) => {
		if (req.headers[GUARD_HEADER] !== "1") { res.writeHead(403); res.end(); return; }
		if (req.method !== "POST") { sendJson(res, 405, { ok: false, error: "Method Not Allowed (use POST)" }); return; }
		let body;
		try { body = await readBody(req, MAX_BODY_BYTES); }
		catch (error) { sendJson(res, 413, { ok: false, error: String((error && error.message) || error) }); return; }
		try { sendJson(res, 200, await importPayload(ctx, body)); }
		catch (error) { sendJson(res, 400, { ok: false, error: String((error && error.message) || error) }); }
	}, "upload");
}

export { apply, inject, name, importPayload, encodeSegment, projectKey };
