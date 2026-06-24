import React from 'react';
import { StatusIndicator, ExpandableSection, Box, SpaceBetween } from '@cloudscape-design/components';

class ToolActivity extends React.Component {
    constructor(props) {
        super(props);
        this.state = { activities: [] };
        this.endRef = React.createRef();
    }

    cleanup() {
        this.setState({ activities: [] });
    }

    addToolCall(name, input) {
        this.setState(prev => ({
            activities: [...prev.activities, {
                id: Date.now(),
                name,
                input,
                status: 'in-progress',
                result: null,
                error: null,
                timestamp: new Date(),
            }]
        }), () => this.endRef.current?.scrollIntoView({ behavior: 'smooth' }));
    }

    addToolResult(toolUseId, status, content) {
        this.setState(prev => ({
            activities: prev.activities.map(a =>
                a.status === 'in-progress' ? { ...a, status, result: content, error: status === 'error' ? content : null } : a
            )
        }));
    }

    _formatInput(input) {
        if (!input || typeof input !== 'object') return String(input || '');
        // Show key params concisely
        return Object.entries(input)
            .filter(([, v]) => v !== undefined && v !== null && v !== '')
            .map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : v}`)
            .join('\n');
    }

    _formatResult(result) {
        if (!result) return '';
        if (typeof result === 'string') {
            // Truncate long results
            return result.length > 500 ? result.substring(0, 500) + '…' : result;
        }
        if (Array.isArray(result)) {
            return result.map(r => r.text || JSON.stringify(r)).join('\n').substring(0, 500);
        }
        return JSON.stringify(result, null, 2).substring(0, 500);
    }

    render() {
        const { activities } = this.state;

        if (activities.length === 0) {
            return (
                <Box textAlign="center" color="text-body-secondary" padding="l">
                    Tool calls will appear here during the conversation.
                </Box>
            );
        }

        return (
            <div className="tool-activity">
                <SpaceBetween size="xs">
                    {activities.map(a => (
                        <div key={a.id} className="tool-activity-item">
                            <ExpandableSection
                                variant="footer"
                                headerText={
                                    <span style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                                        <StatusIndicator type={
                                            a.status === 'in-progress' ? 'in-progress' :
                                            a.status === 'error' ? 'error' : 'success'
                                        }>
                                            {a.name}
                                        </StatusIndicator>
                                    </span>
                                }
                            >
                                <SpaceBetween size="xxs">
                                    <div>
                                        <Box variant="awsui-key-label">Parameters</Box>
                                        <pre className="tool-activity-code">{this._formatInput(a.input)}</pre>
                                    </div>
                                    {a.result && (
                                        <div>
                                            <Box variant="awsui-key-label">Result</Box>
                                            <pre className="tool-activity-code">{this._formatResult(a.result)}</pre>
                                        </div>
                                    )}
                                    {a.error && !a.result && (
                                        <div>
                                            <Box variant="awsui-key-label" color="text-status-error">Error</Box>
                                            <pre className="tool-activity-code">{a.error}</pre>
                                        </div>
                                    )}
                                </SpaceBetween>
                            </ExpandableSection>
                        </div>
                    ))}
                </SpaceBetween>
                <div ref={this.endRef} />
            </div>
        );
    }
}

export default ToolActivity;
