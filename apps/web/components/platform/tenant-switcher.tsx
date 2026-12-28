"use client";

import * as React from "react";
import { Check, ChevronsUpDown, Loader2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { TextTooltip, TooltipProvider } from "@/components/ui/tooltip";
import { formatTenantDisplay } from "@/lib/display-format";
import type { TenantDepartment, TenantInfo, TenantRole, TenantUsage } from "@/lib/platform-api";
import { UI_CONFIG } from "@/lib/ui-config";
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
  loading?: boolean;
  switching?: boolean;
}

export function TenantSwitcherSkeleton({ className }: { className?: string }) {
  return (
    <div
      role="status"
      aria-label="正在加载工作空间"
      className={cn(
        "flex h-[118px] flex-col justify-between rounded-xl border border-[#dfeae6] bg-[#ffffff] p-3 text-[#162422] shadow-xs",
        className,
      )}
    >
      <div className="flex items-center gap-2.5">
        <Skeleton className="h-7 w-7 shrink-0 rounded-lg" />
        <div className="min-w-0 flex-1 space-y-1.5">
          <Skeleton className="h-3.5 w-24" />
          <Skeleton className="h-2.5 w-32" />
        </div>
        <Skeleton className="h-4 w-4 shrink-0 rounded" />
      </div>

      <div className="flex items-center gap-1.5">
        <Skeleton className="h-5 w-14 rounded-full" />
        <Skeleton className="h-5 w-16 rounded-full" />
      </div>

      <div className="space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <Skeleton className="h-2.5 w-16" />
          <Skeleton className="h-2.5 w-12" />
        </div>
        <Skeleton className="h-1.5 w-full rounded-full" />
      </div>
    </div>
  );
}

function TenantAvatar({
  initials,
  isPersonal,
}: {
  initials: string;
  isPersonal: boolean;
}) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-xs font-semibold select-none",
        isPersonal
          ? "border border-[#cce0da] bg-[#e4f0ec] text-[#124d46]"
          : "bg-gradient-to-br from-[#187a6e] to-[#124d46] text-white shadow-xs",
      )}
    >
      {initials}
    </span>
  );
}

export function TenantSwitcher({
  tenants,
  activeTenantId,
  departments,
  usage,
  onSwitchTenant,
  className,
  loading = false,
  switching = false,
}: TenantSwitcherProps) {
  const [open, setOpen] = React.useState(false);

  const activeTenant = React.useMemo(
    () => tenants.find((t) => t.id === activeTenantId) ?? tenants[0] ?? null,
    [tenants, activeTenantId],
  );

  if (loading && !tenants.length) {
    return <TenantSwitcherSkeleton className={className} />;
  }

  const display = activeTenant ? formatTenantDisplay(activeTenant) : null;
  const roleLabel = activeTenant
    ? (ROLE_LABELS[activeTenant.role] ?? activeTenant.role)
    : "";
  const deptList = departments ?? activeTenant?.departments ?? [];
  const used = usage?.used_tokens ?? 0;
  const quota = usage?.monthly_token_quota ?? 0;
  const ratio = quota > 0 ? Math.min(100, Math.round((used / quota) * 100)) : 0;
  const barTone =
    ratio >= 90 ? "bg-[#c4363c]" : ratio >= 75 ? "bg-[#9a5b13]" : "bg-[#187a6e]";

  const summaryLine = activeTenant
    ? `${roleLabel}${deptList.length ? ` · ${deptList.length} 部门` : ""}${quota > 0 ? ` · ${ratio}%` : ""}`
    : "暂无可用空间";

  const maxVisibleDepts = UI_CONFIG.sidebar.maxVisibleDepartments;
  const visibleDepts = deptList.slice(0, maxVisibleDepts);
  const hiddenDepts = deptList.slice(maxVisibleDepts);
  const allDeptNames = deptList.map((d) => d.name).join("、");
  const showSearch = tenants.length >= UI_CONFIG.select.searchThreshold;
  const canUseCommand = showSearch && typeof ResizeObserver !== "undefined";

  const handleSelectTenant = (tenantId: string) => {
    setOpen(false);
    if (!switching && tenantId !== activeTenant?.id) {
      onSwitchTenant(tenantId);
    }
  };

  const renderTenantRowContent = (tenant: TenantInfo) => {
    const d = formatTenantDisplay(tenant);
    const isActive = tenant.id === activeTenant?.id;
    const tRole = ROLE_LABELS[tenant.role] ?? tenant.role;
    return (
      <>
        <TenantAvatar initials={d.initials} isPersonal={d.isPersonal} />
        <div className="min-w-0 flex-1 text-left">
          <div className="truncate text-sm font-medium leading-tight text-[#162422]">
            {d.primary}
          </div>
          {d.secondary ? (
            <div className="mt-0.5 truncate font-mono text-[11px] leading-tight text-[#5b6e6a]">
              {d.secondary}
            </div>
          ) : null}
        </div>
        <Badge className="shrink-0 whitespace-nowrap border-[#187a6e]/20 bg-[#f2f7f5] px-1.5 py-0 text-[10px] font-medium text-[#187a6e]">
          {tRole}
        </Badge>
        {isActive ? (
          <Check
            aria-hidden="true"
            className="h-3.5 w-3.5 shrink-0 text-[#187a6e]"
          />
        ) : (
          <span className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        )}
      </>
    );
  };

  return (
    <div
      className={cn(
        "rounded-xl border border-[#dfeae6] bg-[#ffffff] p-2.5 text-[#162422] shadow-xs",
        className,
      )}
    >
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <button
            type="button"
            aria-label="切换租户"
            aria-busy={switching || undefined}
            title={display?.fullLabel ?? "切换租户"}
            disabled={!tenants.length}
            className={cn(
              "flex w-full items-center gap-2.5 rounded-lg px-1.5 py-1 text-left transition-colors hover:bg-[#f6faf8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/35 disabled:cursor-not-allowed disabled:opacity-60",
              open && "bg-[#f2f7f5]",
            )}
          >
            <TenantAvatar
              initials={display?.initials ?? "空"}
              isPersonal={display?.isPersonal ?? true}
            />
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm font-semibold leading-tight text-[#162422]">
                {display?.primary ?? "未选择空间"}
              </div>
              <div className="mt-0.5 truncate text-[11px] leading-tight text-[#5b6e6a]">
                {summaryLine}
              </div>
            </div>
            {switching ? (
              <Loader2
                aria-hidden="true"
                className="h-4 w-4 shrink-0 animate-spin text-[#187a6e] motion-reduce:animate-none"
              />
            ) : (
              <ChevronsUpDown
                aria-hidden="true"
                className="h-4 w-4 shrink-0 text-[#5b6e6a]"
              />
            )}
          </button>
        </PopoverTrigger>

        <PopoverContent
          align="start"
          collisionPadding={UI_CONFIG.popover.collisionPadding}
          className="w-[268px] max-w-[calc(100vw-2rem)] p-0"
        >
          <div className="flex items-center justify-between border-b border-[#ebf2ef] px-3 py-2">
            <span className="text-xs font-medium text-[#5b6e6a]">
              切换工作空间 ({tenants.length})
            </span>
          </div>

          {canUseCommand ? (
            <Command>
              <CommandInput placeholder="搜索工作空间或账号…" />
              <CommandList className="max-h-[288px]">
                <CommandEmpty>未找到匹配的工作空间</CommandEmpty>
                <CommandGroup>
                  {tenants.map((tenant) => {
                    const d = formatTenantDisplay(tenant);
                    const isActive = tenant.id === activeTenant?.id;
                    return (
                      <CommandItem
                        key={tenant.id}
                        value={`${d.primary} ${d.secondary} ${tenant.name} ${tenant.slug} ${tenant.id}`}
                        title={d.fullLabel}
                        onSelect={() => handleSelectTenant(tenant.id)}
                        className={cn(
                          "flex items-center gap-2.5 px-2.5 py-2",
                          isActive && "bg-[#e4f0ec]/75 text-[#124d46]",
                        )}
                      >
                        {renderTenantRowContent(tenant)}
                      </CommandItem>
                    );
                  })}
                </CommandGroup>
              </CommandList>
            </Command>
          ) : (
            <div
              role="listbox"
              aria-label="工作空间列表"
              className="max-h-[288px] space-y-0.5 overflow-y-auto p-1.5"
            >
              {tenants.map((tenant) => {
                const d = formatTenantDisplay(tenant);
                const isActive = tenant.id === activeTenant?.id;
                return (
                  <button
                    key={tenant.id}
                    type="button"
                    role="option"
                    aria-selected={isActive}
                    title={d.fullLabel}
                    onClick={() => handleSelectTenant(tenant.id)}
                    className={cn(
                      "flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm transition-colors hover:bg-[#edf6f3] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/35",
                      isActive && "bg-[#e4f0ec]/75 text-[#124d46]",
                    )}
                  >
                    {renderTenantRowContent(tenant)}
                  </button>
                );
              })}
            </div>
          )}
        </PopoverContent>
      </Popover>

      {deptList.length > 0 ? (
        <div className="mt-2 flex flex-wrap items-center gap-1 border-t border-[#ebf2ef] pt-2">
          {visibleDepts.map((dept) => (
            <Badge
              key={dept.id}
              title={dept.name}
              className="max-w-[116px] truncate bg-[#f6faf8] px-2 py-0.5 text-[11px] font-normal text-[#4a5f5b]"
            >
              {dept.name}
            </Badge>
          ))}
          {hiddenDepts.length > 0 ? (
            <TooltipProvider delayDuration={UI_CONFIG.tooltipDelayMs}>
              <TextTooltip
                content={
                  <div className="space-y-0.5">
                    <div className="font-medium text-white/90">
                      全部部门 ({deptList.length})
                    </div>
                    <div className="text-white/80">{allDeptNames}</div>
                  </div>
                }
              >
                <span
                  tabIndex={0}
                  title={allDeptNames}
                  aria-label={`还有 ${hiddenDepts.length} 个部门：${allDeptNames}`}
                  className="inline-flex cursor-default items-center rounded-full border border-[#d7e5e0] bg-[#e4f0ec]/70 px-2 py-0.5 text-[11px] font-medium text-[#124d46]"
                >
                  +{hiddenDepts.length}
                </span>
              </TextTooltip>
            </TooltipProvider>
          ) : null}
        </div>
      ) : null}

      {usage ? (
        <div className="mt-2 rounded-lg border border-[#dfeae6] bg-[#f6faf8] px-2.5 py-2">
          <div className="flex items-center justify-between gap-2 text-[11px]">
            <span className="shrink-0 text-[#5b6e6a]">月度 Token 配额</span>
            <span className="truncate font-mono font-medium tabular-nums text-[#162422]">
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
