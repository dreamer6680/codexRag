"use client";

import * as React from "react";
import { Badge } from "@/components/ui/badge";
import type { TenantDepartment, TenantInfo, TenantRole, TenantUsage } from "@/lib/platform-api";
import { cn } from "@/lib/utils";

const ROLE_LABELS: Record<TenantRole, string> = {
  platform_admin: "平台管理员",
  tenant_admin: "租户管理员",
  dept_editor: "部门编辑",
  member: "成员",
  auditor: "审计员",
};

export interface TenantSwitcherProps {
  tenants: TenantInfo[];
  activeTenantId: string;
  departments?: TenantDepartment[];
  usage?: TenantUsage | null;
  onSwitchTenant: (tenantId: string) => void;
  className?: string;
}

export function TenantSwitcher({
  tenants,
  activeTenantId,
  departments,
  usage,
  onSwitchTenant,
  className,
}: TenantSwitcherProps) {
  const activeTenant = React.useMemo(
    () => tenants.find((t) => t.id === activeTenantId) ?? tenants[0] ?? null,
    [tenants, activeTenantId],
  );

  const deptList = departments ?? activeTenant?.departments ?? [];
  const used = usage?.used_tokens ?? 0;
  const quota = usage?.monthly_token_quota ?? 0;
  const ratio = quota > 0 ? Math.min(100, Math.round((used / quota) * 100)) : 0;
  const barTone =
    ratio >= 90 ? "bg-[#c4363c]" : ratio >= 75 ? "bg-[#9a5b13]" : "bg-[#187a6e]";

  return (
    <div
      className={cn(
        "rounded-xl border border-[#dfeae6] bg-[#ffffff] p-3.5 text-[#162422] shadow-xs",
        className,
      )}
    >
      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <label
            htmlFor="platform-tenant-select"
            className="shrink-0 text-xs font-medium text-[#5b6e6a]"
          >
            当前租户
          </label>
          {activeTenant ? (
            <Badge className="shrink-0 whitespace-nowrap border-[#187a6e]/25 bg-[#f2f7f5] text-[#187a6e]">
              {ROLE_LABELS[activeTenant.role] ?? activeTenant.role}
            </Badge>
          ) : null}
        </div>
        <select
          id="platform-tenant-select"
          aria-label="切换租户"
          value={activeTenant?.id ?? ""}
          onChange={(event) => onSwitchTenant(event.target.value)}
          className="h-8 w-full min-w-0 rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-2.5 text-sm font-medium text-[#162422] focus:border-[#187a6e] focus:outline-none"
        >
          {tenants.map((tenant) => (
            <option key={tenant.id} value={tenant.id}>
              {tenant.name}
            </option>
          ))}
        </select>
      </div>

      {deptList.length > 0 ? (
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
          <span className="text-xs text-[#5b6e6a]">部门：</span>
          {deptList.map((dept) => (
            <Badge key={dept.id} className="bg-[#f6faf8] text-[#4a5f5b]">
              {dept.name}
            </Badge>
          ))}
        </div>
      ) : null}

      {usage ? (
        <div className="mt-3 rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-2.5">
          <div className="flex items-center justify-between text-xs">
            <span className="text-[#5b6e6a]">月度 Token 配额</span>
            <span className="font-medium text-[#162422]">
              {used.toLocaleString()} / {quota.toLocaleString()} ({ratio}%)
            </span>
          </div>
          <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-[#dfeae6]">
            <div
              role="progressbar"
              aria-valuenow={ratio}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label="月度 Token 配额使用率"
              className={cn("h-full rounded-full transition-all", barTone)}
              style={{ width: `${ratio}%` }}
            />
          </div>
        </div>
      ) : null}
    </div>
  );
}
