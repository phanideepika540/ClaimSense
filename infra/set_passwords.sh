#!/usr/bin/env bash
# Set a permanent password for each pilot user, after `cdk deploy ClaimSenseAuth`.
# Run in AWS CloudShell (or any bash with AWS credentials):   bash infra/set_passwords.sh [user ...]
# With no arguments it asks for every user in pilot_users.json. Passwords are read without echo,
# so they are not shown on screen or kept in shell history. Policy: 12+ chars, upper, lower, digit, symbol.
set -euo pipefail
REGION="${AWS_REGION:-us-east-1}"
HERE="$(cd "$(dirname "$0")" && pwd)"

POOL=$(aws cloudformation describe-stacks --region "$REGION" --stack-name ClaimSenseAuth \
  --query "Stacks[0].Outputs[?OutputKey=='CognitoUserPoolId'].OutputValue" --output text)
echo "user pool: $POOL"

if [ "$#" -gt 0 ]; then USERS="$*"; else
  USERS=$(python3 -c "import json,sys; print(' '.join(json.load(open(sys.argv[1]))['users']))" "$HERE/pilot_users.json")
fi

for u in $USERS; do
  read -r -s -p "password for $u: " P; echo
  aws cognito-idp admin-set-user-password --region "$REGION" --user-pool-id "$POOL" \
    --username "$u" --password "$P" --permanent
  echo "  $u: set"
done
unset P
