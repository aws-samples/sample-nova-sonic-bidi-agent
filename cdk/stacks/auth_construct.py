"""Authentication Construct for Cognito User Pool, Identity Pool, and IAM roles.

Encapsulates all Cognito resources needed for browser-based authentication
and temporary AWS credential vending for AgentCore WebSocket access.
"""

from aws_cdk import (
    CfnOutput,
    RemovalPolicy,
    aws_cognito as cognito,
    aws_iam as iam,
)
from constructs import Construct


class AuthConstruct(Construct):
    """CDK Construct for Cognito authentication resources.

    Parameters
    ----------
    scope : Construct
        Parent construct.
    id : str
        Construct identifier.
    agentcore_runtime_arn : str
        ARN of the AgentCore CfnRuntime, used to scope the
        authenticated role's IAM policy.
    """

    def __init__(
        self,
        scope: Construct,
        id: str,
        *,
        agentcore_runtime_arn: str,
    ) -> None:
        super().__init__(scope, id)

        # --- Cognito User Pool ---
        self.user_pool = cognito.UserPool(
            self,
            "UserPool",
            sign_in_aliases=cognito.SignInAliases(email=True),
            self_sign_up_enabled=False,
            auto_verify=cognito.AutoVerifiedAttrs(email=True),
            removal_policy=RemovalPolicy.DESTROY,
        )

        # --- Cognito User Pool Client ---
        self.user_pool_client = cognito.UserPoolClient(
            self,
            "UserPoolClient",
            user_pool=self.user_pool,
            generate_secret=False,
            auth_flows=cognito.AuthFlow(
                user_password=True,
                user_srp=True,
            ),
        )

        # --- Cognito Identity Pool ---
        self.identity_pool = cognito.CfnIdentityPool(
            self,
            "IdentityPool",
            allow_unauthenticated_identities=False,
            cognito_identity_providers=[
                cognito.CfnIdentityPool.CognitoIdentityProviderProperty(
                    client_id=self.user_pool_client.user_pool_client_id,
                    provider_name=self.user_pool.user_pool_provider_name,
                ),
            ],
        )

        # --- Authenticated IAM Role ---
        self.authenticated_role = iam.Role(
            self,
            "AuthenticatedRole",
            assumed_by=iam.FederatedPrincipal(
                "cognito-identity.amazonaws.com",
                conditions={
                    "StringEquals": {
                        "cognito-identity.amazonaws.com:aud": self.identity_pool.ref,
                    },
                    "ForAnyValue:StringLike": {
                        "cognito-identity.amazonaws.com:amr": "authenticated",
                    },
                },
                assume_role_action="sts:AssumeRoleWithWebIdentity",
            ),
            inline_policies={
                "AgentCoreAccess": iam.PolicyDocument(
                    statements=[
                        iam.PolicyStatement(
                            actions=[
                                "bedrock-agentcore:InvokeAgentRuntime",
                                "bedrock-agentcore:InvokeAgentRuntimeWithWebSocketStream",
                                "bedrock-agentcore:InvokeRuntime",
                                "bedrock-agentcore:InvokeRuntimeWithResponseStream",
                            ],
                            resources=[
                                agentcore_runtime_arn,
                                f"{agentcore_runtime_arn}/*",
                            ],
                        ),
                    ],
                ),
            },
        )

        # --- Attach Authenticated Role to Identity Pool ---
        cognito.CfnIdentityPoolRoleAttachment(
            self,
            "IdentityPoolRoleAttachment",
            identity_pool_id=self.identity_pool.ref,
            roles={"authenticated": self.authenticated_role.role_arn},
        )

        # --- Expose attributes ---
        self.user_pool_id = self.user_pool.user_pool_id
        self.user_pool_client_id = self.user_pool_client.user_pool_client_id
        self.identity_pool_id = self.identity_pool.ref

        # --- Stack Outputs ---
        CfnOutput(
            self,
            "CognitoUserPoolId",
            value=self.user_pool_id,
            description="Cognito User Pool ID",
        )
        CfnOutput(
            self,
            "CognitoUserPoolClientId",
            value=self.user_pool_client_id,
            description="Cognito User Pool Client ID",
        )
        CfnOutput(
            self,
            "CognitoIdentityPoolId",
            value=self.identity_pool_id,
            description="Cognito Identity Pool ID",
        )
