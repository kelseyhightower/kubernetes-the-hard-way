locals {
  house_price_state_key = "house-price-predictor/terraform.tfstate"
  house_price_state_arn = "${aws_s3_bucket.state.arn}/${local.house_price_state_key}"
  house_price_lock_arn  = "${local.house_price_state_arn}.tflock"
}

resource "aws_iam_role" "house_price_provisioner" {
  name               = "house-price-provisioner"
  assume_role_policy = aws_iam_role.provisioner.assume_role_policy
  tags               = { Name = "house-price-provisioner", ResourceType = "iam-role" }
}

resource "aws_iam_role_policy" "house_price_provisioner" {
  name = "house-price-terraform"
  role = aws_iam_role.house_price_provisioner.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ListAppState"
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = aws_s3_bucket.state.arn
        Condition = {
          StringEquals = { "s3:prefix" = ["env:/", local.house_price_state_key] }
        }
      },
      {
        Sid      = "ReadWriteAppState"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = local.house_price_state_arn
      },
      {
        Sid      = "ManageAppStateLock"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = local.house_price_lock_arn
      },
      {
        Sid    = "ManageGitHubOIDCProvider"
        Effect = "Allow"
        Action = [
          "iam:CreateOpenIDConnectProvider", "iam:GetOpenIDConnectProvider",
          "iam:DeleteOpenIDConnectProvider", "iam:ListOpenIDConnectProviderTags",
          "iam:TagOpenIDConnectProvider", "iam:UntagOpenIDConnectProvider",
          "iam:AddClientIDToOpenIDConnectProvider", "iam:RemoveClientIDFromOpenIDConnectProvider",
          "iam:UpdateOpenIDConnectProviderThumbprint"
        ]
        Resource = "arn:${local.partition}:iam::${var.project_account_id}:oidc-provider/token.actions.githubusercontent.com"
      },
      {
        Sid    = "RemoveLegacyDeployRole"
        Effect = "Allow"
        Action = [
          "iam:GetRole", "iam:ListRoleTags", "iam:ListRolePolicies", "iam:GetRolePolicy",
          "iam:ListAttachedRolePolicies", "iam:ListInstanceProfilesForRole",
          "iam:DeleteRolePolicy", "iam:DeleteRole"
        ]
        Resource = "arn:${local.partition}:iam::${var.project_account_id}:role/house-price-github-deploy"
      },
      {
        Sid    = "RemoveLegacyTunnelDocument"
        Effect = "Allow"
        Action = [
          "ssm:DescribeDocument", "ssm:DescribeDocumentPermission", "ssm:GetDocument",
          "ssm:ModifyDocumentPermission", "ssm:DeleteDocument"
        ]
        Resource = "${local.lab_ssm_arn}:document/house-price-kubernetes-api"
      }
    ]
  })
}
