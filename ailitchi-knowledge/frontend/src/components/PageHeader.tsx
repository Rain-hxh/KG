/**
 * 模块名称：页面标题组件
 *
 * 职责：统一展示页面标题、说明文字和右侧操作区，减少 MVP 页面重复布局代码。
 */

import { Space, Typography } from "antd";
import type { ReactNode } from "react";

export function PageHeader(props: { title: string; description: string; extra?: ReactNode }) {
  return (
    <div className="page-header">
      <div>
        <Typography.Title level={2} className="page-title">{props.title}</Typography.Title>
        <Typography.Paragraph type="secondary" className="page-description">
          {props.description}
        </Typography.Paragraph>
      </div>
      {props.extra ? <Space>{props.extra}</Space> : null}
    </div>
  );
}
