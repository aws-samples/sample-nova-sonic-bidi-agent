"""CloudWatch Monitoring and Alarms Construct.

Provides a CloudWatch dashboard, SNS alarm topic, and CloudWatch alarms
for AgentCore metrics.
"""

from aws_cdk import (
    Duration,
    aws_cloudwatch as cw,
    aws_cloudwatch_actions as cw_actions,
    aws_sns as sns,
    aws_sns_subscriptions as subs,
)
from constructs import Construct


class MonitoringConstruct(Construct):
    """Monitoring resources: dashboard, SNS topic, and CloudWatch alarms."""

    def __init__(
        self,
        scope: Construct,
        id: str,
        *,
        project_name: str,
        environment: str,
        alarm_sns_email: str | None = None,
        error_rate_threshold: int = 5,
    ) -> None:
        super().__init__(scope, id)

        prefix = f"{project_name}-{environment}"

        # SNS topic for alarm notifications
        self.sns_topic = sns.Topic(
            self, "AlarmTopic",
            topic_name=f"{prefix}-alarms",
            display_name=f"{prefix} CloudWatch Alarms",
        )
        if alarm_sns_email:
            self.sns_topic.add_subscription(subs.EmailSubscription(alarm_sns_email))

        # AgentCore metrics
        ns = "AWS/AgentCore"
        dims = {"WorkloadName": f"{prefix}-workload"}

        invocations = cw.Metric(namespace=ns, metric_name="InvocationCount",
                                dimensions_map=dims, statistic="Sum", period=Duration.minutes(5))
        errors = cw.Metric(namespace=ns, metric_name="ErrorCount",
                           dimensions_map=dims, statistic="Sum", period=Duration.minutes(5))
        latency_p50 = cw.Metric(namespace=ns, metric_name="Latency",
                                dimensions_map=dims, statistic="p50", period=Duration.minutes(5))
        latency_p90 = cw.Metric(namespace=ns, metric_name="Latency",
                                dimensions_map=dims, statistic="p90", period=Duration.minutes(5))
        latency_p99 = cw.Metric(namespace=ns, metric_name="Latency",
                                dimensions_map=dims, statistic="p99", period=Duration.minutes(5))

        error_rate = cw.MathExpression(
            expression="IF(invocations > 0, errors / invocations * 100, 0)",
            using_metrics={"errors": errors, "invocations": invocations},
            period=Duration.minutes(5),
        )

        # Dashboard
        self.dashboard = cw.Dashboard(self, "Dashboard", dashboard_name=f"{prefix}-dashboard")
        self.dashboard.add_widgets(
            cw.GraphWidget(title="Invocation Count", left=[invocations], width=12),
            cw.GraphWidget(title="Error Rate (%)", left=[error_rate], width=12),
        )
        self.dashboard.add_widgets(
            cw.GraphWidget(title="Latency (p50/p90/p99)",
                           left=[latency_p50, latency_p90, latency_p99], width=24),
        )

        # Error rate alarm
        self.error_alarm = cw.Alarm(
            self, "AgentCoreHighErrorRate",
            alarm_name=f"{prefix}-agentcore-high-error-rate",
            alarm_description=f"AgentCore error rate exceeded {error_rate_threshold}% over 5 minutes",
            metric=error_rate,
            threshold=error_rate_threshold,
            evaluation_periods=1,
            comparison_operator=cw.ComparisonOperator.GREATER_THAN_THRESHOLD,
            treat_missing_data=cw.TreatMissingData.NOT_BREACHING,
        )
        self.error_alarm.add_alarm_action(cw_actions.SnsAction(self.sns_topic))
