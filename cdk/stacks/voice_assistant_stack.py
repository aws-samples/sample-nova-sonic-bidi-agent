"""Voice Assistant CDK Stack.

Defines all infrastructure resources for the AgentCore production deployment.
"""

from aws_cdk import CfnOutput, Fn, RemovalPolicy, Stack, aws_ecr as ecr, aws_iam as iam, aws_logs as logs
from aws_cdk import aws_bedrockagentcore as agentcore
from constructs import Construct

from stacks.auth_construct import AuthConstruct
from stacks.frontend_construct import FrontendHostingConstruct
from stacks.monitoring_construct import MonitoringConstruct


class VoiceAssistantStack(Stack):
    """Main CDK stack for the Voice Assistant AgentCore deployment.

    Accepts context variables for environment, project_name, and region
    to support multi-environment deployments.
    """

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # Read context variables
        self.environment_name = self.node.try_get_context("environment") or "dev"
        self.project_name = self.node.try_get_context("project_name") or "voice-assistant"
        self.deploy_region = self.node.try_get_context("region") or "us-east-1"
        self.project_tag_key = self.node.try_get_context("project_tag_key") or "Project"
        self.project_tag_value = self.node.try_get_context("project_tag_value") or "voice-assistant"

        # Import the existing ECR repository (created manually before CDK bootstrap)
        ecr_repo_name = self.node.try_get_context("ecr_repo_name") or "voice-assistant-backend"
        self.ecr_repo = ecr.Repository.from_repository_name(
            self, "EcrRepository", ecr_repo_name
        )

        # CloudWatch Log Group for AgentCore workload
        self.log_group = logs.LogGroup(
            self,
            "AgentCoreLogGroup",
            log_group_name=f"/agentcore/{self.project_name}-{self.environment_name}",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )

        # --- Task 4.3: IAM Execution Role for AgentCore ---
        ecr_repo_name = self.node.try_get_context("ecr_repo_name") or "voice-assistant-backend"
        self.agentcore_execution_role = iam.Role(
            self,
            "AgentCoreExecutionRole",
            role_name=f"{self.project_name}-{self.environment_name}-agentcore-role",
            assumed_by=iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
            description="Execution role for AgentCore voice assistant workload",
            inline_policies={
                "ECRPullAccess": iam.PolicyDocument(
                    statements=[
                        iam.PolicyStatement(
                            sid="ECRImageAccess",
                            actions=[
                                "ecr:BatchCheckLayerAvailability",
                                "ecr:GetDownloadUrlForLayer",
                                "ecr:BatchGetImage",
                            ],
                            resources=[
                                f"arn:aws:ecr:{self.deploy_region}:{self.account}:repository/{ecr_repo_name}",
                            ],
                        ),
                        iam.PolicyStatement(
                            sid="ECRTokenAccess",
                            actions=["ecr:GetAuthorizationToken"],
                            resources=["*"],
                        ),
                    ]
                ),
            },
        )

        # --- Task 5.1: Bedrock permissions scoped to Nova Sonic model ---
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="BedrockInvokeModel",
                actions=[
                    "bedrock:InvokeModel",
                    "bedrock:InvokeModelWithResponseStream",
                    "bedrock:InvokeModelWithBidirectionalStream",
                ],
                resources=[
                    f"arn:aws:bedrock:{self.deploy_region}::foundation-model/amazon.nova-2-sonic-v1:0",
                ],
            )
        )

        # --- Task 5.2: EC2 read permissions (Describe*) ---
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="EC2DescribeReadOnly",
                actions=["ec2:Describe*"],
                resources=["*"],
            )
        )

        # --- Task 5.2: EC2 write permissions with tag-based condition ---
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="EC2WriteTagScoped",
                actions=[
                    "ec2:StartInstances",
                    "ec2:StopInstances",
                    "ec2:RebootInstances",
                ],
                resources=["*"],
                conditions={
                    "StringEquals": {
                        f"aws:ResourceTag/{self.project_tag_key}": self.project_tag_value,
                    },
                },
            )
        )

        # --- Task 5.3: SSM read-only permissions (not resource-scopeable) ---
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="SSMReadOnly",
                actions=[
                    "ssm:DescribeInstanceInformation",
                    "ssm:GetCommandInvocation",
                    "ssm:ListCommands",
                    "ssm:ListCommandInvocations",
                    "ssm:ListDocuments",
                    "ssm:DescribeDocument",
                    "ssm:DescribeInstancePatches",
                    "ssm:DescribePatchBaselines",
                    "ssm:GetPatchBaseline",
                ],
                resources=["*"],
            )
        )

        # --- Task 5.3: SSM SendCommand scoped to project-tagged instances ---
        # ssm:SendCommand authorizes against BOTH the target instances and the
        # document. Restricting the instance resource with the same Project tag
        # condition used for EC2 writes prevents command execution on any other
        # SSM-managed instance in the account (Finding IAM-02).
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="SSMSendCommandTagScoped",
                actions=["ssm:SendCommand"],
                resources=[
                    f"arn:aws:ec2:{self.deploy_region}:{self.account}:instance/*",
                ],
                conditions={
                    "StringEquals": {
                        f"aws:ResourceTag/{self.project_tag_key}": self.project_tag_value,
                    },
                },
            )
        )

        # SendCommand also needs access to the SSM documents it runs. Documents
        # are not tagged per-instance, so they are granted separately; command
        # execution is still gated by the tag-scoped instance permission above.
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="SSMSendCommandDocuments",
                actions=["ssm:SendCommand"],
                resources=[
                    f"arn:aws:ssm:{self.deploy_region}::document/AWS-*",
                    f"arn:aws:ssm:{self.deploy_region}:{self.account}:document/*",
                ],
            )
        )

        # --- Task 5.4: Backup read-only permissions (not resource-scopeable) ---
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="BackupReadOnly",
                actions=[
                    "backup:ListBackupJobs",
                    "backup:ListBackupPlans",
                    "backup:ListBackupVaults",
                    "backup:DescribeBackupJob",
                    "backup:DescribeBackupVault",
                    "backup:GetBackupPlan",
                    "backup:ListBackupSelections",
                    "backup:GetBackupSelection",
                ],
                resources=["*"],
            )
        )

        # --- Task 5.4: Backup StartBackupJob scoped to project-tagged vault ---
        # backup:StartBackupJob with Resource "*" would allow backing up any
        # resource to any vault, creating an exfiltration path (Finding IAM-02).
        # Restrict to vaults carrying the Project tag, matching the EC2/SSM
        # write-scoping pattern.
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="BackupStartJobTagScoped",
                actions=["backup:StartBackupJob"],
                resources=[
                    f"arn:aws:backup:{self.deploy_region}:{self.account}:backup-vault:*",
                ],
                conditions={
                    "StringEquals": {
                        f"aws:ResourceTag/{self.project_tag_key}": self.project_tag_value,
                    },
                },
            )
        )

        # --- Task 5.4: STS GetCallerIdentity ---
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="STSGetCallerIdentity",
                actions=["sts:GetCallerIdentity"],
                resources=["*"],
            )
        )

        # --- Task 5.5: CloudWatch Logs permissions scoped to log group ---
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="CloudWatchLogsWrite",
                actions=[
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:DescribeLogGroups",
                    "logs:DescribeLogStreams",
                    "logs:PutLogEvents",
                ],
                resources=[
                    self.log_group.log_group_arn,
                    f"{self.log_group.log_group_arn}:*",
                    f"arn:aws:logs:{self.deploy_region}:{self.account}:log-group:/aws/bedrock-agentcore/runtimes/*",
                ],
            )
        )

        # --- AgentCore observability permissions ---
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="XRayTracing",
                actions=[
                    "xray:PutTraceSegments",
                    "xray:PutTelemetryRecords",
                    "xray:GetSamplingRules",
                    "xray:GetSamplingTargets",
                ],
                resources=["*"],
            )
        )
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="CloudWatchMetrics",
                actions=["cloudwatch:PutMetricData"],
                resources=["*"],
                conditions={
                    "StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"},
                },
            )
        )
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="WorkloadIdentity",
                actions=[
                    "bedrock-agentcore:GetWorkloadAccessToken",
                    "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
                    "bedrock-agentcore:GetWorkloadAccessTokenForUserId",
                ],
                resources=[
                    f"arn:aws:bedrock-agentcore:{self.deploy_region}:{self.account}:workload-identity-directory/default",
                    f"arn:aws:bedrock-agentcore:{self.deploy_region}:{self.account}:workload-identity-directory/default/workload-identity/*",
                ],
            )
        )

        # --- Task 4.1 & 4.2: AgentCore Runtime Workload ---
        # Using L1 CfnRuntime (AWS::BedrockAgentCore::Runtime) instead of alpha L2
        # construct which generates the unsupported AWS::Bedrock::AgentCoreWorkload type.
        ecr_image_uri = (
            f"{self.account}.dkr.ecr.{self.deploy_region}.{Stack.of(self).url_suffix}"
            f"/{self.ecr_repo.repository_name}:latest"
        )
        self.agentcore_runtime = agentcore.CfnRuntime(
            self,
            "AgentCoreRuntime",
            agent_runtime_name=f"{self.project_name.replace('-', '_')}_{self.environment_name}_workload",
            agent_runtime_artifact=agentcore.CfnRuntime.AgentRuntimeArtifactProperty(
                container_configuration=agentcore.CfnRuntime.ContainerConfigurationProperty(
                    container_uri=ecr_image_uri,
                ),
            ),
            role_arn=self.agentcore_execution_role.role_arn,
            network_configuration=agentcore.CfnRuntime.NetworkConfigurationProperty(
                network_mode="PUBLIC",
            ),
            environment_variables={
                "AWS_DEFAULT_REGION": self.deploy_region,
                "WS_PORT": "8080",
                "VOICE_ID": "matthew",
                "DEPLOY_VERSION": "2",
            },
        )

        # --- AgentCore Memory for session persistence ---
        memory_execution_role = iam.Role(
            self,
            "MemoryExecutionRole",
            role_name=f"{self.project_name}-{self.environment_name}-memory-role",
            assumed_by=iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name(
                    "AmazonBedrockAgentCoreMemoryBedrockModelInferenceExecutionRolePolicy"
                ),
            ],
        )

        self.agentcore_memory = agentcore.CfnMemory(
            self,
            "AgentCoreMemory",
            name=f"{self.project_name.replace('-', '_')}_{self.environment_name}_memory",
            event_expiry_duration=30,
            memory_execution_role_arn=memory_execution_role.role_arn,
            memory_strategies=[
                agentcore.CfnMemory.MemoryStrategyProperty(
                    semantic_memory_strategy=agentcore.CfnMemory.SemanticMemoryStrategyProperty(
                        name="semantic",
                        description="Extract key facts from voice conversations",
                    ),
                ),
            ],
        )

        # Grant the runtime role permission to use the memory
        self.agentcore_execution_role.add_to_policy(
            iam.PolicyStatement(
                sid="AgentCoreMemoryAccess",
                actions=[
                    "bedrock-agentcore:Retrieve",
                    "bedrock-agentcore:CreateSession",
                    "bedrock-agentcore:GetSession",
                    "bedrock-agentcore:EndSession",
                    "bedrock-agentcore:PutEvents",
                ],
                resources=[
                    self.agentcore_memory.attr_memory_arn,
                    f"{self.agentcore_memory.attr_memory_arn}/*",
                ],
            )
        )

        # Pass the memory ID to the runtime as an environment variable
        self.agentcore_runtime.add_property_override(
            "EnvironmentVariables.AGENTCORE_MEMORY_ID",
            self.agentcore_memory.attr_memory_id,
        )
        self.agentcore_runtime.add_property_override(
            "EnvironmentVariables.LOG_LEVEL",
            "DEBUG",
        )

        # --- ADOT / OpenTelemetry environment variables for observability ---
        self.agentcore_runtime.add_property_override(
            "EnvironmentVariables.AGENT_OBSERVABILITY_ENABLED",
            "true",
        )
        self.agentcore_runtime.add_property_override(
            "EnvironmentVariables.OTEL_PYTHON_DISTRO",
            "aws_distro",
        )
        self.agentcore_runtime.add_property_override(
            "EnvironmentVariables.OTEL_PYTHON_CONFIGURATOR",
            "aws_configurator",
        )
        self.agentcore_runtime.add_property_override(
            "EnvironmentVariables.OTEL_EXPORTER_OTLP_PROTOCOL",
            "http/protobuf",
        )
        self.agentcore_runtime.add_property_override(
            "EnvironmentVariables.OTEL_TRACES_EXPORTER",
            "otlp",
        )

        # --- Task 8: CloudWatch Monitoring and Alarms ---
        alarm_sns_email = self.node.try_get_context("alarm_sns_email") or ""
        error_rate_threshold = self.node.try_get_context("alarm_error_rate_threshold") or 5

        self.monitoring = MonitoringConstruct(
            self,
            "Monitoring",
            project_name=self.project_name,
            environment=self.environment_name,
            alarm_sns_email=alarm_sns_email if alarm_sns_email else None,
            error_rate_threshold=int(error_rate_threshold),
        )

        # --- Cognito Authentication ---
        self.auth = AuthConstruct(
            self,
            "Auth",
            agentcore_runtime_arn=self.agentcore_runtime.attr_agent_runtime_arn,
        )

        # --- CloudFront + S3 Frontend Hosting ---
        self.frontend = FrontendHostingConstruct(
            self,
            "FrontendHosting",
        )

        # --- AgentCore WebSocket Endpoint Output ---
        CfnOutput(
            self,
            "AgentCoreEndpoint",
            value=Fn.join("", [
                "wss://bedrock-agentcore.",
                self.deploy_region,
                ".amazonaws.com/runtimes/",
                self.agentcore_runtime.attr_agent_runtime_arn,
                "/ws",
            ]),
            description="AgentCore WebSocket endpoint URL for the frontend",
        )

        CfnOutput(
            self,
            "AgentCoreMemoryId",
            value=self.agentcore_memory.attr_memory_id,
            description="AgentCore Memory ID for session persistence",
        )
