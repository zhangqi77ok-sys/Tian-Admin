import React from 'react';
import { AlertTriangle, Home, RotateCcw } from 'lucide-react';
import { Button } from './ui/Button';

interface ErrorBoundaryProps {
  children: React.ReactNode;
  onGoHome?: () => void;
}

interface ErrorBoundaryState {
  hasError: boolean;
  errorMessage: string;
}

export class ErrorBoundary extends React.Component<ErrorBoundaryProps, ErrorBoundaryState> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, errorMessage: '' };
  }

  static getDerivedStateFromError(error: unknown): ErrorBoundaryState {
    const message =
      error instanceof Error
        ? error.message
        : typeof error === 'string'
          ? error
          : '发生未知渲染异常';
    return { hasError: true, errorMessage: message };
  }

  componentDidCatch(error: unknown, errorInfo: React.ErrorInfo): void {
    console.error('[ErrorBoundary] 页面渲染异常:', error, errorInfo);
  }

  private handleRetry = (): void => {
    this.setState({ hasError: false, errorMessage: '' });
  };

  render(): React.ReactNode {
    if (!this.state.hasError) {
      return this.props.children;
    }

    return (
      <div className="ant-card flex min-h-[360px] flex-col items-center justify-center p-8 text-center">
        <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-amber-50 text-amber-600">
          <AlertTriangle className="h-6 w-6" />
        </div>
        <h2 className="text-base font-semibold text-black/85">当前页面渲染异常</h2>
        <p className="mt-1.5 max-w-lg text-xs text-black/55">
          {this.state.errorMessage || '数据格式或组件状态异常，已隔离错误以防止整页白屏。'}
        </p>
        <div className="mt-5 flex items-center gap-2.5">
          <Button variant="primary" size="sm" onClick={this.handleRetry}>
            <RotateCcw className="h-3.5 w-3.5" />
            重试渲染
          </Button>
          {this.props.onGoHome && (
            <Button
              variant="default"
              size="sm"
              onClick={() => {
                this.setState({ hasError: false, errorMessage: '' });
                this.props.onGoHome?.();
              }}
            >
              <Home className="h-3.5 w-3.5" />
              返回工作台
            </Button>
          )}
        </div>
      </div>
    );
  }
}
