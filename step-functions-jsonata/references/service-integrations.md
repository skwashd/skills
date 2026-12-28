# Service integrations

This is the grounding table for Task `Resource` ARNs. Copy the Doc URL into the Task's `Comment` field so the ARN is sourced rather than invented.

Three integration patterns:

| Pattern | ARN suffix | Semantics |
|---|---|---|
| Request/Response | (none) | Invoke, wait for a synchronous response, continue. |
| Run-a-Job (`.sync` / `.sync:2`) | `.sync` or `.sync:2` | Invoke, poll for job completion, continue. |
| Wait-for-Callback (`.waitForTaskToken`) | `.waitForTaskToken` | Invoke, pause until external caller calls `SendTaskSuccess`/`Failure` with the task token. |

**Express workflow constraint:** only Request/Response is supported. No `.sync`, no `.waitForTaskToken`, no Activities, and Distributed Map cannot be hosted as a parent.

## Core integrations

### Lambda

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| Request/Response | `arn:aws:states:::lambda:invoke` | `lambda:InvokeFunction` |
| Wait-for-Callback | `arn:aws:states:::lambda:invoke.waitForTaskToken` | `lambda:InvokeFunction` |

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/connect-lambda.html

Retryable errors to consider: `Lambda.TooManyRequestsException`, `Lambda.ServiceException`, `Lambda.AWSLambdaException`, `Lambda.SdkClientException`, `Lambda.Unknown`.

### Nested Step Functions

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| Async | `arn:aws:states:::states:startExecution` | `states:StartExecution` |
| Sync | `arn:aws:states:::states:startExecution.sync` | `states:StartExecution`, `states:DescribeExecution`, `states:StopExecution`, plus `events:PutTargets`, `events:PutRule`, `events:DescribeRule` on the managed rule |
| Sync v2 | `arn:aws:states:::states:startExecution.sync:2` | same as Sync. Use when the child may return a JSON object; `.sync` stringifies the cause. |
| Wait-for-Callback | `arn:aws:states:::states:startExecution.waitForTaskToken` | `states:StartExecution` |

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/connect-stepfunctions.html

Pattern: Standard parent invokes Express children via `.sync:2` for high-throughput idempotent sequences.

### DynamoDB (optimized)

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| GetItem | `arn:aws:states:::dynamodb:getItem` | `dynamodb:GetItem` |
| PutItem | `arn:aws:states:::dynamodb:putItem` | `dynamodb:PutItem` |
| UpdateItem | `arn:aws:states:::dynamodb:updateItem` | `dynamodb:UpdateItem` |
| DeleteItem | `arn:aws:states:::dynamodb:deleteItem` | `dynamodb:DeleteItem` |

For Query and Scan, use the AWS SDK integration: `arn:aws:states:::aws-sdk:dynamodb:query` / `:scan`. IAM: `dynamodb:Query` / `dynamodb:Scan`.

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/connect-ddb.html

Retryable: `DynamoDB.ThrottlingException`, `DynamoDB.ProvisionedThroughputExceededException`.

### SNS

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| Publish | `arn:aws:states:::sns:publish` | `sns:Publish` |
| Wait-for-Callback | `arn:aws:states:::sns:publish.waitForTaskToken` | `sns:Publish` |

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/connect-sns.html

### SQS

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| SendMessage | `arn:aws:states:::sqs:sendMessage` | `sqs:SendMessage` |
| Wait-for-Callback | `arn:aws:states:::sqs:sendMessage.waitForTaskToken` | `sqs:SendMessage` |

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/connect-sqs.html

### EventBridge

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| PutEvents | `arn:aws:states:::events:putEvents` | `events:PutEvents` |
| Wait-for-Callback | `arn:aws:states:::events:putEvents.waitForTaskToken` | `events:PutEvents` |

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/connect-eventbridge.html

## Compute and data integrations

### ECS / Fargate (RunTask)

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| Request/Response | `arn:aws:states:::ecs:runTask` | `ecs:RunTask`, `iam:PassRole` |
| Sync | `arn:aws:states:::ecs:runTask.sync` | `ecs:RunTask`, `ecs:StopTask`, `ecs:DescribeTasks`, `iam:PassRole`, plus events-trio |
| Wait-for-Callback | `arn:aws:states:::ecs:runTask.waitForTaskToken` | `ecs:RunTask`, `iam:PassRole` |

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/connect-ecs.html

### AWS Batch

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| Sync | `arn:aws:states:::batch:submitJob.sync` | `batch:SubmitJob`, `batch:DescribeJobs`, `batch:TerminateJob`, plus events-trio |
| Sync v2 | `arn:aws:states:::batch:submitJob.sync:2` | same; bypasses container-override injection |

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/connect-batch.html

### Glue

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| Sync | `arn:aws:states:::glue:startJobRun.sync` | `glue:StartJobRun`, `glue:GetJobRun`, `glue:GetJobRuns`, `glue:BatchStopJobRun` |
| Async | `arn:aws:states:::glue:startJobRun` | `glue:StartJobRun` |

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/connect-glue.html

### SageMaker

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| Training (sync) | `arn:aws:states:::sagemaker:createTrainingJob.sync` | `sagemaker:CreateTrainingJob`, `sagemaker:DescribeTrainingJob`, `sagemaker:StopTrainingJob`, `iam:PassRole`, plus events-trio |
| Endpoint / Transform | `arn:aws:states:::sagemaker:<action>[.sync]` | per-action SageMaker permissions |

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/connect-sagemaker.html

### Athena

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| Query (sync) | `arn:aws:states:::athena:startQueryExecution.sync` | `athena:StartQueryExecution`, `athena:GetQueryExecution`, `athena:GetQueryResults`, `athena:StopQueryExecution` |

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/connect-athena.html

### API Gateway

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| Invoke | `arn:aws:states:::apigateway:invoke` | `execute-api:Invoke` |
| Wait-for-Callback | `arn:aws:states:::apigateway:invoke.waitForTaskToken` | `execute-api:Invoke` |

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/connect-api-gateway.html

### HTTP Task (EventBridge Connections)

| Pattern | Resource ARN | IAM actions |
|---|---|---|
| Invoke | `arn:aws:states:::http:invoke` | `states:InvokeHTTPEndpoint` on the state machine's own ARN (the emitters bind it from `--name`, limited by `states:HTTPMethod` and, when `ApiEndpoint` is literal and there are no `QueryParameters`, `states:HTTPEndpoint`); `events:RetrieveConnectionCredentials` on the connection ARN (from `InvocationConfig.ConnectionArn`, which AWS recommends for public and private HTTPS calls, or `Authentication.ConnectionArn`; `"*"` if either is computed); `secretsmanager:GetSecretValue` and `secretsmanager:DescribeSecret` on `arn:aws:secretsmanager:*:*:secret:events!connection/*` |

Docs: https://docs.aws.amazon.com/step-functions/latest/dg/connect-third-party-apis.html and, for the permissions, https://docs.aws.amazon.com/step-functions/latest/dg/call-https-apis.html. Tag-based conditions (`aws:ResourceTag/...`) on `states:InvokeHTTPEndpoint` are not supported.

**60-second hard cap** regardless of `TimeoutSeconds`. Failure raises `States.Http.Socket`.

## Generic AWS SDK integration

For any AWS service not on the list above, use:

```
arn:aws:states:::aws-sdk:<service>:<action>
arn:aws:states:::aws-sdk:<service>:<action>.waitForTaskToken
```

The SDK action name is **not** reliably the IAM action. Some operations are authorised by a differently named action: S3 `headObject` needs `s3:GetObject` on the object and `listObjectsV2` needs `s3:ListBucket` on the bucket, so `s3:HeadObject` and `s3:ListObjectsV2` (which do not exist) would deploy and then fail with AccessDenied. The SDK service name is not always the IAM prefix either: `bedrockruntime` → `bedrock`, `sfn` → `states`, `cloudwatchlogs` → `logs`, `elasticloadbalancingv2` → `elasticloadbalancing`, `efs` → `elasticfilesystem`, `eventbridge` → `events`, `sesv2` → `ses`.

`scripts/_infer_iam.py` grants only verified mappings:

| SDK Resource suffix | IAM action | Resource |
|---|---|---|
| `s3:getObject`, `s3:headObject` | `s3:GetObject` (+ `s3:GetObjectVersion` when `VersionId` is set) | `arn:aws:s3:::<Bucket>/<Key>` |
| `s3:putObject` | `s3:PutObject` | `arn:aws:s3:::<Bucket>/<Key>` |
| `s3:deleteObject` | `s3:DeleteObject` (+ `s3:DeleteObjectVersion` with `VersionId`) | `arn:aws:s3:::<Bucket>/<Key>` |
| `s3:listObjectsV2`, `s3:listObjects` | `s3:ListBucket` | `arn:aws:s3:::<Bucket>` |
| `dynamodb:getItem`, `putItem`, `updateItem`, `deleteItem`, `query`, `scan` | `dynamodb:<Action>` | the table (and `/index/*` for query and scan) |
| `bedrockruntime:invokeModel`, `converse` | `bedrock:InvokeModel` | `ModelId` when it is an ARN |
| `bedrockruntime:invokeModelWithResponseStream`, `converseStream` | `bedrock:InvokeModelWithResponseStream` | `ModelId` when it is an ARN |

A literal `Bucket` or `Key` scopes the resource; a computed one widens only that part (`<Bucket>/*`, or `"*"` without a bucket). Every other SDK action is reported as unresolved (`W_IAM_UNRESOLVED` from the validator, exit 2 from the emitters) with the API-name guess as a hint, for example `aws-sdk:kinesis:putRecords` suggests `kinesis:PutRecords`. Check the action in the [Service Authorization Reference](https://docs.aws.amazon.com/service-authorization/latest/reference/reference_policies_actions-resources-contextkeys.html) and supply it with `--extra-iam`. For S3, note that `HeadObject` and `GetObject` on a missing key return 403 rather than 404 unless the role also has `s3:ListBucket` on the bucket.

Prefer an optimised integration where one exists, for example `arn:aws:states:::bedrock:invokeModel` over `aws-sdk:bedrockruntime:invokeModel` (the SDK service name has no hyphen).

Doc: https://docs.aws.amazon.com/step-functions/latest/dg/supported-services-awssdk.html

Over 200 services are supported. The AWS CLI uses the same camelCase operation names as the SDK integration, which helps when writing the `Resource`; it does not tell you the IAM action.

## Distributed Map ItemReader / ResultWriter

Not Task integrations but use the same ARN shape:

| Resource ARN | Purpose | IAM actions |
|---|---|---|
| `arn:aws:states:::s3:getObject` | ItemReader: CSV/JSON/JSONL/Parquet from S3 | `s3:GetObject` on the object |
| `arn:aws:states:::s3:listObjectsV2` | ItemReader: iterate object keys | `s3:ListBucket` on the bucket, `s3:GetObject` on `<bucket>/<prefix>*` |
| `arn:aws:states:::s3:putObject` | ResultWriter: write results back to S3 | `s3:PutObject`, `s3:GetObject`, `s3:ListMultipartUploadParts`, `s3:AbortMultipartUpload` on `<bucket>/<prefix>/*` |

For Distributed Map execution-role permissions on the state machine itself: `states:StartExecution` on the state machine's own ARN and `states:DescribeExecution` on `arn:aws:states:<region>:<account>:execution:<name>:*`, plus `states:RedriveExecution` if you redrive Map Runs (not inferred: add it with `--extra-iam`). The ASL does not contain its own name, so every emitter builds these ARNs from `--name`: `Fn::Sub` with `${AWS::Partition}`, `${AWS::Region}` and `${AWS::AccountId}` in CloudFormation and SAM, `aws_sfn_state_machine.this.arn` in Terraform, `cdk.Aws.*` tokens in CDK, and the caller's partition, region and account in the CLI deploy.sh. The validator's preview shows them as `arn:${Partition}:states:${Region}:${AccountId}:stateMachine:${StateMachineName}`. KMS-encrypted buckets also need `kms:Decrypt`, `kms:Encrypt` and `kms:GenerateDataKey` on the key. Source: https://docs.aws.amazon.com/step-functions/latest/dg/iam-policies-eg-dist-map.html

## When an integration isn't listed

Either it doesn't exist (check AWS docs), or it's a brand-new service that only works via the AWS SDK integration. Default to the `aws-sdk:<service>:<action>` pattern and populate the Task's `Comment` with the AWS documentation URL.
