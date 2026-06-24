"""Frontend Hosting Construct for CloudFront + S3 static site deployment.

Creates an S3 bucket with blocked public access, a CloudFront distribution
with Origin Access Control (OAC), cache policies for static assets vs index.html,
BucketDeployment for uploading React build output, and custom error responses
for SPA routing.
"""

import os

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    aws_cloudfront as cloudfront,
    aws_cloudfront_origins as origins,
    aws_s3 as s3,
    aws_s3_deployment as s3deploy,
)
from constructs import Construct


class FrontendHostingConstruct(Construct):
    """CDK Construct for hosting the React frontend via CloudFront and S3.

    Parameters
    ----------
    scope : Construct
        Parent construct.
    id : str
        Construct identifier.
    websocket_url : str, optional
        WebSocket endpoint URL for output reference.
    """

    def __init__(
        self,
        scope: Construct,
        id: str,
        *,
        websocket_url: str | None = None,
    ) -> None:
        super().__init__(scope, id)

        # --- 7.1: S3 bucket with public access blocked ---
        self.site_bucket = s3.Bucket(
            self,
            "FrontendBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )

        # --- 7.2: CloudFront distribution with OAC ---
        # Create Origin Access Control for S3
        oac = cloudfront.S3OriginAccessControl(
            self,
            "FrontendOAC",
            description="OAC for frontend S3 bucket",
        )

        # Cache policy for static assets (max-age=86400)
        static_cache_policy = cloudfront.CachePolicy(
            self,
            "StaticAssetsCachePolicy",
            cache_policy_name=f"StaticAssets-{id}",
            default_ttl=Duration.seconds(86400),
            max_ttl=Duration.seconds(86400),
            min_ttl=Duration.seconds(86400),
            enable_accept_encoding_gzip=True,
            enable_accept_encoding_brotli=True,
        )

        # Cache policy for index.html (max-age=0, no-cache)
        no_cache_policy = cloudfront.CachePolicy(
            self,
            "IndexNoCachePolicy",
            cache_policy_name=f"IndexNoCache-{id}",
            default_ttl=Duration.seconds(0),
            max_ttl=Duration.seconds(0),
            min_ttl=Duration.seconds(0),
        )

        # S3 origin using OAC
        s3_origin = origins.S3BucketOrigin.with_origin_access_control(
            self.site_bucket,
            origin_access_control=oac,
        )

        # --- 7.3 & 7.5: CloudFront distribution with cache behaviors and error responses ---
        self.distribution = cloudfront.Distribution(
            self,
            "FrontendDistribution",
            default_root_object="index.html",
            default_behavior=cloudfront.BehaviorOptions(
                origin=s3_origin,
                cache_policy=no_cache_policy,
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
            ),
            additional_behaviors={
                "static/*": cloudfront.BehaviorOptions(
                    origin=s3_origin,
                    cache_policy=static_cache_policy,
                    viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                ),
            },
            # --- 7.5: Custom error responses for SPA routing ---
            error_responses=[
                cloudfront.ErrorResponse(
                    http_status=403,
                    response_http_status=200,
                    response_page_path="/index.html",
                    ttl=Duration.seconds(0),
                ),
                cloudfront.ErrorResponse(
                    http_status=404,
                    response_http_status=200,
                    response_page_path="/index.html",
                    ttl=Duration.seconds(0),
                ),
            ],
        )

        # --- 7.4: BucketDeployment to upload React build output ---
        build_path = os.path.join(os.path.dirname(__file__), "..", "..", "build")
        s3deploy.BucketDeployment(
            self,
            "DeployFrontend",
            sources=[s3deploy.Source.asset(build_path)],
            destination_bucket=self.site_bucket,
            distribution=self.distribution,
            distribution_paths=["/*"],
        )

        # Expose the distribution domain name
        self.distribution_domain_name = self.distribution.distribution_domain_name

        # Outputs
        CfnOutput(
            self,
            "CloudFrontDomainName",
            value=self.distribution_domain_name,
            description="CloudFront distribution domain name for the frontend",
        )

        if websocket_url:
            CfnOutput(
                self,
                "WebSocketUrl",
                value=websocket_url,
                description="WebSocket endpoint URL for the frontend",
            )
