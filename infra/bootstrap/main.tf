variable "github_repo" { default = "Abhimanyu9988/Abhimanyu9988.github.io" }
# The repo uses GitHub's immutable OIDC subject: owner and repo are pinned by numeric ID, so a renamed or
# re-created repo with the same name can never assume the lab role.
variable "github_subject_prefix" { default = "repo:Abhimanyu9988@32825278/Abhimanyu9988.github.io@1423743121" }
variable "region" { default = "eu-central-1" }
provider "aws" { region = var.region }
data "aws_caller_identity" "me" {}

locals {
  acct      = data.aws_caller_identity.me.account_id
  boundary  = "arn:aws:iam::${local.acct}:policy/hero-pipeline-boundary"
  lab_roles = "arn:aws:iam::${local.acct}:role/hero-lab-*"
  instances = ["t3.medium", "t3.large", "t4g.medium", "t4g.large", "m7g.large", "c7g.large"]
}

resource "aws_s3_bucket" "state" { bucket = "hero-pipeline-tfstate-${local.acct}" }
resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_iam_openid_connect_provider" "gh" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_policy_document" "trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.gh.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["${var.github_subject_prefix}:environment:aws-lab"]
    }
  }
}

resource "aws_iam_role" "lab" {
  name                 = "hero-pipeline-lab"
  assume_role_policy   = data.aws_iam_policy_document.trust.json
  max_session_duration = 7200
  permissions_boundary = aws_iam_policy.boundary.arn
}

resource "aws_iam_policy" "boundary" {
  name = "hero-pipeline-boundary"
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Sid = "Regional", Effect = "Allow", Resource = "*",
      Action = ["eks:*", "eks-auth:*", "ec2:*", "ecs:*", "ecr:*", "elasticloadbalancing:*",
      "autoscaling:Describe*", "logs:*", "cloudwatch:*", "sqs:*", "events:*", "ssm:GetParameter*",
      "application-autoscaling:*"],
    Condition = { StringEquals = { "aws:RequestedRegion" = var.region } } },
    { Sid = "GlobalRead", Effect = "Allow", Resource = "*",
    Action = ["pricing:*", "sts:GetCallerIdentity", "iam:Get*", "iam:List*"] },
    { Sid    = "TfState", Effect = "Allow",
      Action = ["s3:ListBucket", "s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
    Resource = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"] },
    { Sid = "LabRolesMustCarryBoundary", Effect = "Allow", Resource = local.lab_roles,
      Action = ["iam:CreateRole", "iam:PutRolePermissionsBoundary", "iam:AttachRolePolicy",
      "iam:DetachRolePolicy", "iam:PutRolePolicy", "iam:DeleteRolePolicy"],
    Condition = { StringEquals = { "iam:PermissionsBoundary" = local.boundary } } },
    { Sid      = "LabRoleLifecycle", Effect = "Allow",
      Resource = [local.lab_roles, "arn:aws:iam::${local.acct}:instance-profile/hero-lab-*"],
      Action = ["iam:DeleteRole", "iam:TagRole", "iam:UntagRole", "iam:CreateInstanceProfile",
        "iam:DeleteInstanceProfile", "iam:AddRoleToInstanceProfile",
    "iam:RemoveRoleFromInstanceProfile", "iam:TagInstanceProfile"] },
    { Sid = "PassLabRolesOnly", Effect = "Allow", Action = "iam:PassRole", Resource = local.lab_roles,
      Condition = { StringEquals = { "iam:PassedToService" = [
    "eks.amazonaws.com", "ec2.amazonaws.com", "pods.eks.amazonaws.com", "ecs-tasks.amazonaws.com",
    "lambda.amazonaws.com"] } } },
    # Serverless labs (Abhi approved, 7 Dec 2026): S3 buckets, DynamoDB tables and Lambda functions, but only ones
    # named hero-lab-*. The Join the team table and function (showmerit-join, hero-pipeline-join) never match, and
    # IAM users and access keys stay denied (NoEscalation). Buckets have no Region in their ARN, so a lab can also
    # make a hero-lab-* bucket in a second Region; tables, functions and mappings stay in var.region.
    { Sid = "LabServerless", Effect = "Allow",
      Action = ["s3:CreateBucket", "s3:DeleteBucket", "s3:ListBucket", "s3:*Object", "dynamodb:*", "lambda:CreateFunction",
      "lambda:GetFunction*", "lambda:UpdateFunctionConfiguration", "lambda:DeleteFunction", "lambda:InvokeFunction"],
      Resource = ["arn:aws:s3:::hero-lab-*", "arn:aws:s3:::hero-lab-*/*",
        "arn:aws:dynamodb:${var.region}:${local.acct}:table/hero-lab-*",
    "arn:aws:lambda:${var.region}:${local.acct}:function:hero-lab-*"] },
    { Sid = "LabTriggers", Effect = "Allow", Resource = "*",
      Action = ["lambda:CreateEventSourceMapping", "lambda:UpdateEventSourceMapping", "lambda:DeleteEventSourceMapping"],
    Condition = { ArnLike = { "lambda:FunctionArn" = "arn:aws:lambda:${var.region}:${local.acct}:function:hero-lab-*" } } },
    # A lab may assume a hero-lab-* role it made (which must carry this boundary), to test what a narrower
    # identity is allowed to do, instead of making an IAM user with access keys.
    { Sid = "AssumeLabRoles", Effect = "Allow", Action = "sts:AssumeRole", Resource = local.lab_roles },
    { Sid    = "EksOidcProvidersForIrsa", Effect = "Allow",
      Action = ["iam:CreateOpenIDConnectProvider", "iam:DeleteOpenIDConnectProvider",
      "iam:TagOpenIDConnectProvider", "iam:UntagOpenIDConnectProvider"],
    Resource = "arn:aws:iam::${local.acct}:oidc-provider/oidc.eks.${var.region}.amazonaws.com/*" },
    { Sid = "ServiceLinkedRoles", Effect = "Allow", Action = "iam:CreateServiceLinkedRole", Resource = "*",
      Condition = { StringEquals = { "iam:AWSServiceName" = ["eks.amazonaws.com",
    "spot.amazonaws.com", "elasticloadbalancing.amazonaws.com", "ecs.amazonaws.com",
    "ecs.application-autoscaling.amazonaws.com"] } } },
    { Sid = "NoIndirectProvisioning", Effect = "Deny", Resource = "*",
      Action = ["autoscaling:Create*", "autoscaling:Update*", "autoscaling:Put*",
        "autoscaling:SetDesiredCapacity", "autoscaling:AttachInstances",
        "eks:CreateNodegroup", "eks:UpdateNodegroupConfig", "eks:UpdateNodegroupVersion",
        "ec2:CreateFleet", "ec2:RequestSpotFleet", "ec2:ModifySpotFleetRequest",
    "ec2:ModifyFleet", "ec2:RequestSpotInstances"] },
    { Sid = "ProtectBoundaryAndPausePolicies", Effect = "Deny",
      Action = ["iam:CreatePolicyVersion", "iam:DeletePolicyVersion", "iam:SetDefaultPolicyVersion",
      "iam:DeletePolicy"],
    Resource = [local.boundary, "arn:aws:iam::${local.acct}:policy/hero-pipeline-pause"] },
    { Sid    = "ProtectPipelineRoles", Effect = "Deny",
      Action = ["iam:Update*", "iam:Put*", "iam:Delete*", "iam:Attach*", "iam:Detach*", "iam:Tag*", "iam:Untag*"],
    Resource = "arn:aws:iam::${local.acct}:role/hero-pipeline-*" },
    { Sid = "NoEscalation", Effect = "Deny", Resource = "*",
      Action = ["iam:DeleteRolePermissionsBoundary", "iam:CreateUser", "iam:CreateAccessKey",
    "iam:CreateLoginProfile", "organizations:*", "account:*", "billing:*", "budgets:*"] },
    { Sid      = "AllowedInstanceTypesOnly", Effect = "Deny", Action = "ec2:RunInstances",
      Resource = "arn:aws:ec2:*:*:instance/*",
    Condition = { StringNotEquals = { "ec2:InstanceType" = local.instances } } },
    { Sid = "NoNat", Effect = "Deny", Action = "ec2:CreateNatGateway", Resource = "*" },
    { Sid    = "NoCommitmentsOrPricyNetworking", Effect = "Deny", Resource = "*",
      Action = ["ec2:Purchase*", "ec2:AllocateHosts", "ec2:ModifyHosts", "ec2:CreateCapacityReservation*",
        "ec2:ModifyCapacityReservation*", "ec2:ModifyInstanceCapacityReservationAttributes",
        "ec2:CreateTransitGateway*", "ec2:CreateVpnConnection", "ec2:CreateVpnGateway",
        "ec2:CreateClientVpnEndpoint", "ec2:CreateTrafficMirror*", "ec2:CreateVerifiedAccess*",
        "ec2:CreateIpam*", "ec2:ModifyVolume", "ec2:EnableFastSnapshotRestores",
    "ec2:CreateDefaultVpc"] },
    { Sid = "NoInstanceTypeChangeAfterLaunch", Effect = "Deny", Action = "ec2:ModifyInstanceAttribute",
    Resource = "*", Condition = { Null = { "ec2:Attribute/InstanceType" = "false" } } },
    { Sid = "DefaultTenancyOnly", Effect = "Deny", Action = "ec2:RunInstances",
      Resource  = "arn:aws:ec2:*:*:instance/*",
    Condition = { StringNotEquals = { "ec2:Tenancy" = "default" } } },
    { Sid    = "CheapVolumesOnly", Effect = "Deny", Action = ["ec2:CreateVolume", "ec2:RunInstances"],
      Resource  = "arn:aws:ec2:*:*:volume/*",
    Condition = { StringEquals = { "ec2:VolumeType" = ["io1", "io2"] } } },
    { Sid    = "SmallVolumesOnly", Effect = "Deny", Action = ["ec2:CreateVolume", "ec2:RunInstances"],
      Resource  = "arn:aws:ec2:*:*:volume/*",
    Condition = { NumericGreaterThan = { "ec2:VolumeSize" = 50 } } }
  ] })
}

resource "aws_iam_role_policy_attachment" "lab" {
  role       = aws_iam_role.lab.name
  policy_arn = aws_iam_policy.boundary.arn
}

resource "aws_budgets_budget" "cap" {
  name         = "hero-pipeline-alert"
  budget_type  = "COST"
  limit_amount = "10"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  dynamic "notification" {
    for_each = [50, 80, 100]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = ["abhimanyubajaj98@gmail.com"]
    }
  }
}

resource "aws_iam_policy" "pause" {
  name = "hero-pipeline-pause"
  policy = jsonencode({ Version = "2012-10-17",
  Statement = [{ Effect = "Deny", Action = "*", Resource = "*" }] })
}
resource "aws_iam_role" "budget_action" {
  name = "hero-pipeline-budget-action"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
  Principal = { Service = "budgets.amazonaws.com" }, Action = "sts:AssumeRole" }] })
}
resource "aws_iam_role_policy" "budget_action" {
  role = aws_iam_role.budget_action.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
  Action = ["iam:AttachRolePolicy", "iam:DetachRolePolicy"], Resource = aws_iam_role.lab.arn }] })
}
resource "aws_budgets_budget_action" "pause" {
  budget_name        = aws_budgets_budget.cap.name
  action_type        = "APPLY_IAM_POLICY"
  approval_model     = "AUTOMATIC"
  notification_type  = "ACTUAL"
  execution_role_arn = aws_iam_role.budget_action.arn
  action_threshold {
    action_threshold_type  = "PERCENTAGE"
    action_threshold_value = 80
  }
  definition {
    iam_action_definition {
      policy_arn = aws_iam_policy.pause.arn
      roles      = [aws_iam_role.lab.name]
    }
  }
  subscriber {
    address           = "abhimanyubajaj98@gmail.com"
    subscription_type = "EMAIL"
  }
}

# ---------- ShowMerit "Join the team" (showmerit repo, join/ and deploy/join/) ----------
# Its member list lives in this account but is walled off: the lab role's boundary allows no SES, and DynamoDB and Lambda
# only on hero-lab-* resources,
# and only this role, from the showmerit repo's main branch, can deploy or invoke it.
locals {
  join_name     = "showmerit-join"
  join_region   = "eu-central-1"
  join_boundary = "arn:aws:iam::${local.acct}:policy/${local.join_name}-boundary"
}

resource "aws_iam_policy" "join_boundary" {
  name = "${local.join_name}-boundary"
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Resource = "arn:aws:dynamodb:${local.join_region}:${local.acct}:table/${local.join_name}",
    Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:Scan"] },
    { Effect = "Allow", Action = "ses:SendEmail", Resource = "arn:aws:ses:${local.join_region}:${local.acct}:identity/showmerit.com" },
    { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
    Resource = "arn:aws:logs:${local.join_region}:${local.acct}:log-group:/aws/lambda/${local.join_name}:*" }
  ] })
}

data "aws_iam_policy_document" "join_trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.gh.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition { # main only: pull requests and other branches can never assume it
      test     = "StringLike"
      variable = "token.actions.githubusercontent.com:sub"
      values = ["repo:Abhimanyu9988/showmerit:ref:refs/heads/main",
      "repo:Abhimanyu9988@32825278/showmerit@*:ref:refs/heads/main"]
    }
  }
}

resource "aws_iam_role" "join" {
  name               = "hero-pipeline-join" # under ProtectPipelineRoles, so the lab role can't change it
  assume_role_policy = data.aws_iam_policy_document.join_trust.json
}

resource "aws_iam_role_policy" "join" {
  name = "join-deploy"
  role = aws_iam_role.join.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Sid = "Table", Effect = "Allow", Action = "dynamodb:*",
    Resource = "arn:aws:dynamodb:${local.join_region}:${local.acct}:table/${local.join_name}" },
    { Sid = "KeepMembers", Effect = "Deny", Resource = "*",
      Action = ["dynamodb:DeleteTable", "dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:Scan",
    "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:BatchWriteItem", "dynamodb:ExportTableToPointInTime"] },
    { Sid = "Function", Effect = "Allow", Action = "lambda:*",
    Resource = "arn:aws:lambda:${local.join_region}:${local.acct}:function:${local.join_name}" },
    { Sid = "Api", Effect = "Allow", Action = ["apigateway:GET", "apigateway:POST", "apigateway:PATCH", "apigateway:PUT", "apigateway:DELETE",
    "apigateway:TagResource", "apigateway:UntagResource"],
    Resource = ["arn:aws:apigateway:${local.join_region}::/apis", "arn:aws:apigateway:${local.join_region}::/apis/*", "arn:aws:apigateway:${local.join_region}::/tags/*"] },
    { Sid = "Logs", Effect = "Allow", Resource = "arn:aws:logs:${local.join_region}:${local.acct}:log-group:/aws/lambda/${local.join_name}*",
    Action = ["logs:CreateLogGroup", "logs:DeleteLogGroup", "logs:PutRetentionPolicy", "logs:ListTagsForResource", "logs:TagResource", "logs:UntagResource"] },
    { Sid = "LogsList", Effect = "Allow", Action = ["logs:DescribeLogGroups"], Resource = "*" },
    { Sid = "Sender", Effect = "Allow", Resource = "arn:aws:ses:${local.join_region}:${local.acct}:identity/showmerit.com",
      Action = ["ses:CreateEmailIdentity", "ses:GetEmailIdentity", "ses:DeleteEmailIdentity", "ses:PutEmailIdentityDkimAttributes",
    "ses:PutEmailIdentityDkimSigningAttributes", "ses:TagResource", "ses:UntagResource", "ses:ListTagsForResource"] },
    { Sid = "SesAccount", Effect = "Allow", Action = ["ses:GetAccount", "ses:PutAccountDetails"], Resource = "*" },
    { Sid = "FunctionRoleNeedsBoundary", Effect = "Allow", Resource = "arn:aws:iam::${local.acct}:role/${local.join_name}-fn",
      Action = ["iam:CreateRole", "iam:PutRolePolicy", "iam:AttachRolePolicy", "iam:PutRolePermissionsBoundary"],
    Condition = { StringEquals = { "iam:PermissionsBoundary" = local.join_boundary } } },
    { Sid = "FunctionRole", Effect = "Allow", Resource = "arn:aws:iam::${local.acct}:role/${local.join_name}-fn",
      Action = ["iam:GetRole", "iam:GetRolePolicy", "iam:ListRolePolicies", "iam:ListAttachedRolePolicies",
    "iam:ListInstanceProfilesForRole", "iam:DeleteRolePolicy", "iam:DeleteRole", "iam:TagRole", "iam:UntagRole"] },
    { Sid = "PassFunctionRole", Effect = "Allow", Action = "iam:PassRole", Resource = "arn:aws:iam::${local.acct}:role/${local.join_name}-fn",
    Condition = { StringEquals = { "iam:PassedToService" = "lambda.amazonaws.com" } } },
    { Sid = "NoBoundaryEscape", Effect = "Deny", Action = ["iam:DeleteRolePermissionsBoundary", "iam:CreatePolicyVersion", "iam:DeletePolicy"],
    Resource = "*" },
    { Sid = "State", Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
    Resource = "${aws_s3_bucket.state.arn}/${local.join_name}/*" },
    { Sid = "StateList", Effect = "Allow", Action = "s3:ListBucket", Resource = aws_s3_bucket.state.arn,
    Condition = { StringLike = { "s3:prefix" = ["${local.join_name}/*"] } } },
    { Sid = "Who", Effect = "Allow", Action = "sts:GetCallerIdentity", Resource = "*" }
  ] })
}

output "join_role_arn" { value = aws_iam_role.join.arn }

output "role_arn" { value = aws_iam_role.lab.arn }
output "state_bucket" { value = aws_s3_bucket.state.bucket }
output "region" { value = var.region }
