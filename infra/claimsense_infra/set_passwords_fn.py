"""Custom resource: set each pilot user's Cognito password from its Secrets Manager secret.
Runs with the function's own role, so the person deploying needs no Cognito admin rights.
Never logs or returns a password. Deployed inline (Lambda provides boto3, and cfnresponse for inline code)."""


def handler(event, context, sm=None, idp=None, respond=None):
    if respond is None:
        import cfnresponse
        respond = cfnresponse.send
    physical = event.get("PhysicalResourceId") or "claimsense-pilot-passwords"
    try:
        if event["RequestType"] in ("Create", "Update"):
            props = event["ResourceProperties"]
            if sm is None or idp is None:
                import boto3
            sm = sm or boto3.client("secretsmanager")
            idp = idp or boto3.client("cognito-idp")
            for u in props["Users"]:
                pw = sm.get_secret_value(SecretId=u["SecretArn"])["SecretString"]
                idp.admin_set_user_password(UserPoolId=props["UserPoolId"], Username=u["Username"],
                                            Password=pw, Permanent=True)
                print("password set for", u["Username"])
        respond(event, context, "SUCCESS", {}, physical)
    except Exception as e:  # always answer CloudFormation, or the stack waits an hour
        print("failed:", type(e).__name__, e)
        respond(event, context, "FAILED", {}, physical, reason=f"{type(e).__name__}: {e}")
