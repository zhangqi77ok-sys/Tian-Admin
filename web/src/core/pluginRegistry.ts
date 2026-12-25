import type React from 'react';
import type { RouteId } from '../types/api';

/**
 * 前端业务插件声明接口（Registry + Plugin 模式）。
 *
 * 设计要点：
 * - 用极简的声明式对象替代 App.tsx 中的巨型路由 if/else 分支；
 * - 新增业务域（如未来接入 EHS、CRM、ERP）只需新建一个插件文件并调用 register()，
 *   无需修改 App.tsx 壳层代码，符合开闭原则（OCP）。
 */
export interface FrontendPlugin {
  /** 插件唯一标识（如 core-iam / lowcode-engine / iot-center） */
  id: string;
  /** 中文展示名称 */
  name: string;
  /** 分层：L0_KERNEL 为基础底座，L1_MODULE 为通用中台，L2_VERTICAL 为行业垂直模块 */
  tier: 'L0_KERNEL' | 'L1_MODULE' | 'L2_VERTICAL';
  /** 是否启用（默认 true，可结合租户开关或环境变量动态关闭） */
  enabled?: boolean;
  /** 该插件负责渲染的路由映射表：RouteId -> 页面渲染函数 */
  routes: Partial<Record<RouteId, () => React.ReactNode>>;
}

class FrontendPluginRegistry {
  private plugins = new Map<string, FrontendPlugin>();
  private routeRenderers = new Map<RouteId, () => React.ReactNode>();

  register(plugin: FrontendPlugin): this {
    if (this.plugins.has(plugin.id)) {
      return this;
    }
    this.plugins.set(plugin.id, plugin);
    if (plugin.enabled === false) {
      return this;
    }
    for (const [routeId, renderer] of Object.entries(plugin.routes) as [
      RouteId,
      (() => React.ReactNode) | undefined,
    ][]) {
      if (renderer) {
        this.routeRenderers.set(routeId, renderer);
      }
    }
    return this;
  }

  /** 按当前激活路由解析对应页面节点；未匹配时返回 null 由壳层兜底 */
  resolvePage(routeId: RouteId): React.ReactNode {
    const render = this.routeRenderers.get(routeId);
    return render ? render() : null;
  }

  /** 返回所有已注册插件清单，供调试或平台插件市场展示 */
  listPlugins(): FrontendPlugin[] {
    return Array.from(this.plugins.values());
  }
}

export const frontendPluginRegistry = new FrontendPluginRegistry();
