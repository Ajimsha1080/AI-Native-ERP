"use client";

import React from "react";
import Link from "next/link";
import { Icon } from "./Icon";

interface EmptyStateProps {
  title: string;
  description: string;
  icon?: React.ReactNode;
  actionLabel?: string;
  actionHref?: string;
  onAction?: () => void;
  canPerformAction?: boolean;
}

export function EmptyState({
  title,
  description,
  icon,
  actionLabel,
  actionHref,
  onAction,
  canPerformAction = true,
}: EmptyStateProps) {
  return (
    <div className="empty-state">
      <div className="empty-state-icon" aria-hidden="true">
        {icon || <Icon name="layers" size={20} />}
      </div>
      <h3 className="empty-state-title">{title}</h3>
      <p className="empty-state-desc">{description}</p>
      {actionLabel && canPerformAction && (
        actionHref ? (
          <Link href={actionHref} className="ds-btn ds-btn-secondary ds-btn-md" style={{ marginTop: 16 }}>
            {actionLabel}
          </Link>
        ) : onAction ? (
          <button type="button" onClick={onAction} className="ds-btn ds-btn-secondary ds-btn-md" style={{ marginTop: 16 }}>
            {actionLabel}
          </button>
        ) : null
      )}
    </div>
  );
}
export default EmptyState;
